import os
import unittest

from tests.test_bootstrap import configure_isolated_sqlite

class PackageCompatibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_path = configure_isolated_sqlite('package_compatibility')

        import wsgi
        from app import app, db, run_deploy_bootstrap
        from models import Package, User

        cls.app = app
        cls.db = db
        cls.Package = Package
        cls.User = User
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        run_deploy_bootstrap()
        cls.context = cls.app.app_context()
        cls.context.push()

        user = User(
            username='package-test-owner',
            full_name='Package Test Owner',
            email='package-test-owner@example.com',
            password_hash='not-used',
            role='owner',
            is_active=True,
        )
        db.session.add(user)
        db.session.commit()
        cls.user_id = user.id
        cls.client = cls.app.test_client()

    @classmethod
    def tearDownClass(cls):
        cls.db.session.remove()
        cls.db.engine.dispose()
        cls.context.pop()
        try:
            os.remove(cls.db_path)
        except FileNotFoundError:
            pass

    def setUp(self):
        user = self.db.session.get(self.User, self.user_id)
        with self.client.session_transaction() as session:
            session.clear()
            session['user_id'] = self.user_id
            session['session_version'] = user.session_version

    def tearDown(self):
        self.db.session.rollback()
        self.db.session.query(self.Package).delete()
        self.db.session.commit()

    def test_existing_public_package_routes_still_render(self):
        package = self.Package(
            title='Compatibility Experience',
            slug='compatibility-experience',
            description='Existing Package rendering must remain intact.',
            itinerary='Day 1: Explore.',
            included='Guide.',
            excluded='Flights.',
            published=True,
        )
        self.db.session.add(package)
        self.db.session.commit()

        all_tours = self.client.get('/all_tours')
        detail = self.client.get('/tours/compatibility-experience')

        self.assertEqual(all_tours.status_code, 200)
        self.assertIn(b'Compatibility experience', all_tours.data)
        self.assertEqual(detail.status_code, 200)
        self.assertIn(b'Compatibility experience', detail.data)
        self.assertIn(b'<span>Day 1</span><h3>Explore.</h3>', detail.data)
        self.assertIn(b'Guide.', detail.data)
        self.assertIn(b'Flights.', detail.data)

    def test_pasted_itinerary_is_editable_and_existing_days_are_preserved(self):
        package = self.Package(
            title='MEGHALAYA TOUR PLAN',
            slug='meghalaya-tour-plan',
            description='Tour of Meghalaya.',
            itinerary='This journey starts in Guwahati.\n\nDay 1\nVisit Shillong\nSightseeing\n\u2022\nUmiam Lake\nOvernight Stay\n\u2022\nShillong\nDay 2: Visit Sohra\nDrive to Cherrapunji.',
            published=True,
        )
        self.db.session.add(package)
        self.db.session.commit()
        original = package.itinerary
        public = self.client.get('/tours/meghalaya-tour-plan').data
        self.assertIn(b'Meghalaya tour plan', public)
        self.assertIn(b'<li>Umiam Lake</li>', public)
        self.assertIn(b'<strong>Overnight stay</strong><span>Shillong</span>', public)
        editor = f'/edit_package/{package.id}'
        self.assertIn(b'name="itinerary_title" value="Visit Shillong"', self.client.get(editor).data)

        form = {
            'package_token': package.updated_at.isoformat(),
            'title': package.title, 'description': 'Updated tour description.', 'published': '1',
            'itinerary_builder': '1', 'itinerary_overview': 'This journey starts in Guwahati.',
            'itinerary_title': ['Visit Shillong', 'Visit Sohra'],
            'itinerary_details': ['Sightseeing\r\n- Umiam Lake', 'Drive to Cherrapunji.'],
            'itinerary_stay': ['Shillong', ''],
        }
        self.assertEqual(self.client.post(editor, data=form).status_code, 302)
        self.assertEqual(package.itinerary, original)
        form.update(package_token=package.updated_at.isoformat(),
                    itinerary_title=['Visit Shillong', 'Trek in Sohra'],
                    itinerary_details=['Sightseeing\n- Umiam Lake', 'Follow the village trail.'])
        self.assertEqual(self.client.post(editor, data=form).status_code, 302)
        self.assertIn('Day 2: Trek in Sohra', package.itinerary)
        self.assertIn(b'<h3>Trek in Sohra</h3>', self.client.get('/tours/meghalaya-tour-plan').data)

    def test_existing_package_creation_edit_and_delete_routes_still_work(self):
        create_response = self.client.post('/add_package', data={
            'title': 'Created Compatibility Package',
            'description': 'Created through the existing CMS route.',
            'location': 'Meghalaya',
            'duration': '5 days',
            'price': '10000',
            'category': 'Adventure',
            'best_season': 'October',
            'difficulty': 'Moderate',
            'itinerary': 'Day 1',
            'included': 'Guide',
            'excluded': 'Flights',
            'published': '1',
            'featured': '0',
            'sort_order': '1',
        }, follow_redirects=False)
        self.assertEqual(create_response.status_code, 302)

        package = self.Package.query.filter_by(title='Created Compatibility Package').first()
        self.assertIsNotNone(package)
        package_id = package.id
        original_slug = package.slug

        edit_response = self.client.post(f'/edit_package/{package_id}', data={
            'package_token': package.updated_at.isoformat(),
            'title': 'Edited Compatibility Package',
            'description': 'Edited through the existing CMS route.',
            'published': '1',
            'featured': '1',
            'sort_order': '2',
        }, follow_redirects=False)
        self.assertEqual(edit_response.status_code, 302)

        edited = self.db.session.get(self.Package, package_id)
        self.assertEqual(edited.title, 'Edited Compatibility Package')
        self.assertEqual(edited.description, 'Edited through the existing CMS route.')
        self.assertEqual(edited.slug, original_slug)

        delete_response = self.client.post(f'/delete_package/{package_id}', follow_redirects=False)
        self.assertEqual(delete_response.status_code, 302)
        self.assertIsNone(self.db.session.get(self.Package, package_id))

    def test_existing_package_can_have_zero_package_items(self):
        package = self.Package(
            title='Zero Item Package',
            slug='zero-item-package',
            description='An existing package can remain independent of marketplace services.',
            published=True,
        )
        self.db.session.add(package)
        self.db.session.commit()

        self.assertEqual(package.package_items, [])


class PublicTourTitleTests(unittest.TestCase):
    def test_sentence_case_keeps_tour_place_names_and_leading_numbers(self):
        from package_operations import format_tour_title

        self.assertEqual(format_tour_title('7 Nights 8 Days'), '7 nights 8 days')
        self.assertEqual(format_tour_title('Family Tour Plan'), 'Family tour plan')
        self.assertEqual(format_tour_title('TRUE COLOURS OF THE JAINTIA'), 'True colours of the Jaintia')


class PublicTourPriceTests(unittest.TestCase):
    def test_regular_and_legacy_prices_use_the_same_display(self):
        from package_operations import format_tour_price

        prices = {
            '₹ 23,400.00 per person': ('₹23,400 per person', True),
            '19,999': ('₹19,999', True),
            '6000 pax': ('₹6,000 per person', True),
            'INR 123456.5 / group': ('₹1,23,456.50 per group', True),
            'From Rs. 15000 per person': ('₹15,000 per person', True),
            'price on request': ('Price on request', False),
            'Contact us for family rates': ('Contact us for family rates', False),
            '₹1,500–₹2,000': ('₹1,500–₹2,000', False),
            'US$ 99': ('US$ 99', False),
        }
        for source, display in prices.items():
            with self.subTest(source=source):
                self.assertEqual(format_tour_price(source), display)


if __name__ == '__main__':
    unittest.main()
