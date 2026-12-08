import json
import os
import unittest

from tests.test_bootstrap import configure_isolated_sqlite


class MarketplaceAppearanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_path = configure_isolated_sqlite('marketplace_appearance')

        import wsgi
        from app import app, db

        cls.app = app
        cls.db = db
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        cls.context = cls.app.app_context()
        cls.context.push()
        db.create_all()
        cls.client = app.test_client()

    @classmethod
    def tearDownClass(cls):
        cls.db.session.remove()
        cls.db.engine.dispose()
        cls.context.pop()
        try:
            os.remove(cls.db_path)
        except FileNotFoundError:
            pass

    def test_marketplace_design_routes_are_retired(self):
        routes = {rule.rule for rule in self.app.url_map.iter_rules()}
        for path in ('/workspace/cms/marketplace-appearance', '/workspace/marketplace/appearance'):
            with self.subTest(path=path):
                self.assertNotIn(path, routes)
                self.assertNotIn(path + '/save', routes)
                self.assertEqual(self.client.get(path).status_code, 404)
                self.assertEqual(self.client.post(path + '/save', data={'heading_color': '#eeccaa'}).status_code, 404)

    def test_legacy_font_and_color_overrides_are_ignored_on_public_pages(self):
        from app import get_site_settings

        settings = get_site_settings()
        initial = {field: getattr(settings, field) for field in (
            'body_font', 'heading_font', 'heading_text_color', 'public_config_json',
        )}

        def restore_settings():
            for field, value in initial.items():
                setattr(settings, field, value)
            self.db.session.commit()

        self.addCleanup(restore_settings)
        settings.body_font = 'poppins'
        settings.heading_font = 'montserrat'
        settings.heading_text_color = '#eeccaa'
        settings.public_config_json = json.dumps({'content': {
            'hero_title': 'A custom headline', 'form_name': 'Your Name',
        }, 'theme': {
            'primary_color': '#eeccaa',
            'sections': {'about_header': {'background_color': '#eeccaa'}},
            'marketplace': {'heading_color': '#eeccaa'},
        }})
        self.db.session.commit()
        for path in ('/', '/all_tours', '/about', '/stories', '/marketplace'):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertIn(b'ri-burom-editorial.css', response.data)
                self.assertNotIn(b'#eeccaa', response.data)
                self.assertNotIn(b'fonts.googleapis.com', response.data)
        home = self.client.get('/').data
        self.assertIn(b'A custom headline', home)
        self.assertIn(b'>Name</label>', home)
        self.assertNotIn(b'>Your Name</label>', home)


if __name__ == '__main__':
    unittest.main()
