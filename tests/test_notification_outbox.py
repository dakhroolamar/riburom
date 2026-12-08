import os
import subprocess
import sys
import tempfile
import textwrap
import unittest


class NotificationOutboxIntegrationTests(unittest.TestCase):
    def _run(self, source):
        with tempfile.TemporaryDirectory(prefix='riburom_outbox_') as tmp:
            database_path = os.path.join(tmp, 'outbox.db')
            env = os.environ.copy()
            env.update({
                'APP_ENV': 'testing',
                'TESTING': '1',
                'SECRET_KEY': 'outbox-test-secret',
                'ADMIN_PASSWORD': 'outbox-test-password',
                'DATABASE_URL': f'sqlite:///{database_path}',
                'NOTIFICATION_EMAIL': 'operations@example.com',
            })
            for key in (
                'TWILIO_ACCOUNT_SID',
                'TWILIO_AUTH_TOKEN',
                'TWILIO_FROM_NUMBER',
                'TWILIO_WHATSAPP_FROM',
            ):
                env.pop(key, None)

            completed = subprocess.run(
                [sys.executable, '-c', textwrap.dedent(source)],
                cwd=os.path.dirname(os.path.dirname(__file__)),
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            if completed.returncode != 0:
                self.fail(
                    'Subprocess failed.\n'
                    f'STDOUT:\n{completed.stdout}\n'
                    f'STDERR:\n{completed.stderr}'
                )

    def test_general_enquiry_and_outbox_commit_together(self):
        self._run(
            """
            from unittest.mock import patch

            import wsgi
            from app import app, db, run_deploy_bootstrap
            from models import Message, NotificationOutbox

            app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
            run_deploy_bootstrap()
            client = app.test_client()

            with patch('notifications.dispatch_notification_outbox') as dispatch:
                response = client.post('/send_message', data={
                    'name': 'Outbox Visitor',
                    'email': 'visitor@example.com',
                    'phone': '+911234567890',
                    'travellers': '2',
                    'message': 'Please help plan this trip.',
                })

            assert response.status_code == 302
            with app.app_context():
                message = Message.query.one()
                outbox = NotificationOutbox.query.one()
                assert outbox.source_type == 'general_message'
                assert outbox.source_id == str(message.id)
                assert outbox.channel == 'email'
                assert outbox.recipient == 'operations@example.com'
                assert outbox.status == 'PENDING'
                assert 'Outbox Visitor' in outbox.body
            dispatch.assert_called_once()
            """
        )

    def test_travel_enquiry_can_submit_in_place_without_email(self):
        self._run(
            """
            from unittest.mock import patch

            import wsgi
            from app import app, run_deploy_bootstrap
            from models import Message, NotificationOutbox, SiteSettings

            app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
            run_deploy_bootstrap()
            client = app.test_client()
            form = {
                'enquiry_type': 'travel',
                'name': 'Travel Visitor',
                'phone': '+91 9876543210',
                'travellers': '4',
                'meal_plan': 'MAP',
                'accommodation': 'Deluxe',
                'vehicle': 'Innova',
                'duration': '4 days, 3 nights',
                'travel_start': '2027-02-10',
                'travel_end': '2027-02-13',
                'pickup_drop': 'Shillong hotel',
                'tour_interest': 'Sohra and Dawki',
                'message': 'Child seat',
            }
            headers = {'Accept': 'application/json'}

            invalid = client.post('/send_message', data={**form, 'travel_end': '2027-02-08'}, headers=headers)
            assert invalid.status_code == 400
            assert 'departure on or after arrival' in invalid.json['message']

            with patch('notifications.dispatch_notification_outbox') as dispatch:
                submitted = client.post('/send_message', data=form, headers=headers)
            assert submitted.status_code == 200
            assert 'Your enquiry has been sent' in submitted.json['message']
            assert 'Location' not in submitted.headers
            dispatch.assert_called_once()

            with app.app_context():
                enquiry = Message.query.one()
                assert enquiry.phone == form['phone'] and not enquiry.email
                assert enquiry.travellers == 4
                assert enquiry.travel_dates == '2027-02-10 – 2027-02-13'
                assert enquiry.tour_interest == form['tour_interest']
                notification = NotificationOutbox.query.one()
                for line in (
                    'Meal Plan: MAP', 'Accommodation Preference: Deluxe', 'Vehicle Preference: Innova',
                    'Duration: 4 days, 3 nights', 'Pickup & Drop Location: Shillong hotel',
                    'Special Requirements: Child seat',
                ):
                    assert line in enquiry.message
                    assert line in notification.body

            fallback = client.post('/send_message', data=form, follow_redirects=True)
            assert fallback.history[0].status_code == 303
            assert fallback.history[0].location == '/#travel-enquiry-feedback'
            page = fallback.data.decode()
            assert '<form id="travel-enquiry-form" action="/send_message" method="post"' in page
            assert page.count('Your enquiry has been sent') == 1
            assert page.index('id="travel-enquiry-feedback"') < page.index('Your enquiry has been sent')
            """
        )

    def test_outbox_delivery_updates_exact_record(self):
        self._run(
            """
            from unittest.mock import patch

            from app import app, db, run_deploy_bootstrap
            from models import NotificationOutbox
            import notifications

            run_deploy_bootstrap()
            with app.app_context():
                row = NotificationOutbox(
                    source_type='test',
                    source_id='1',
                    event_type='new_enquiry',
                    channel='email',
                    recipient='operations@example.com',
                    subject='Test',
                    body='Exact row',
                )
                db.session.add(row)
                db.session.commit()
                row_id = row.id

                with (
                    patch.object(notifications, '_brevo_missing_config', return_value=[]),
                    patch.object(notifications, '_brevo_send', return_value=True),
                ):
                    summary = notifications.process_outbox_ids([row_id])

                delivered = db.session.get(NotificationOutbox, row_id)
                assert summary['sent'] == 1
                assert delivered.status == 'SENT'
                assert delivered.attempts == 1
                assert delivered.sent_at is not None
            """
        )


    def test_failed_delivery_is_retried_once_then_deduplicated(self):
        self._run(
            """
            from datetime import datetime, timedelta
            from unittest.mock import patch

            from app import app, db, run_deploy_bootstrap
            from models import NotificationOutbox
            import notifications

            run_deploy_bootstrap()
            with app.app_context():
                row = NotificationOutbox(
                    source_type='synthetic_test',
                    source_id='retry-case',
                    event_type='new_enquiry',
                    channel='email',
                    recipient='approved-test@example.invalid',
                    subject='Synthetic retry',
                    body='No external delivery performed',
                )
                db.session.add(row)
                db.session.commit()
                row_id = row.id

                with (
                    patch.object(notifications, '_brevo_missing_config', return_value=[]),
                    patch.object(notifications, '_brevo_send', side_effect=[False, True]) as send,
                ):
                    first = notifications.process_outbox_ids([row_id])
                    assert first == {'sent': 0, 'failed': 1, 'skipped': 0}
                    failed = db.session.get(NotificationOutbox, row_id)
                    assert failed.status == 'FAILED'
                    assert failed.attempts == 1
                    assert failed.next_attempt_at > datetime.utcnow()

                    # A second consumer cannot replay a retry before its due time.
                    premature = notifications.process_outbox_ids([row_id])
                    assert premature == {'sent': 0, 'failed': 0, 'skipped': 1}
                    assert send.call_count == 1

                    failed.next_attempt_at = datetime.utcnow() - timedelta(seconds=1)
                    db.session.commit()
                    second = notifications.process_outbox_ids([row_id])
                    assert second == {'sent': 1, 'failed': 0, 'skipped': 0}
                    delivered = db.session.get(NotificationOutbox, row_id)
                    assert delivered.status == 'SENT'
                    assert delivered.attempts == 2
                    assert delivered.sent_at is not None

                    # Even another explicit attempt cannot resend a SENT record.
                    third = notifications.process_outbox_ids([row_id])
                    assert third == {'sent': 0, 'failed': 0, 'skipped': 1}
                    assert send.call_count == 2
            """
        )


if __name__ == '__main__':
    unittest.main()
