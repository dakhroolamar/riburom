"""Page-oriented media editing, with bounded uploads and legacy fallbacks."""
import io
import json
import re
from urllib.parse import urlsplit

from flask import has_request_context, abort, jsonify, render_template, request, g
from PIL import Image, UnidentifiedImageError
from sqlalchemy.orm import joinedload, load_only
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy import String, cast, or_, literal, select

from models import db, Package, SiteSettings, AboutContent, TeamMember
from cms_media_models import MediaAsset, MediaCollection, MediaCollectionItem, PageSection
from storage import imgsrc, save_image
from indexnow import notify_indexnow_cms_change, notify_indexnow_paths, public_paths_for_cms_change

COLLECTIONS = {'hero': 'Hero photographs', 'home_gallery': 'Gallery',
               'home_about_gallery': 'About RI BUROM', 'footer_partners': 'Partners & Certifications'}
PAGES = {'home': 'Home', 'tours': 'Explore All Tours', 'tour-detail': 'Tour Detail',
         'marketplace': 'Marketplace', 'provider': 'Provider Profile', 'about': 'About Us',
         'contact': 'Contact', 'footer': 'Footer / Global'}
HOME = [('hero', 'Hero'), ('home_gallery', 'Gallery'),
        ('home_about_gallery', 'About RI BUROM'), ('home_tours', 'Signature Experiences'),
        ('home_why', 'Why RI BUROM'), ('home_blog', 'Blog / Stories'),
        ('home_contact', 'Enquiry'), ('footer_partners', 'Footer')]
MAX_BYTES = 12 * 1024 * 1024
CONTENT = {
    'hero': ['hero_eyebrow', 'hero_title', 'hero_subtitle', 'hero_primary_button', 'hero_secondary_button'],
    'home_about_gallery': ['home_about_eyebrow', 'home_about_title', 'home_about_text'],
    'home_tours': ['home_tours_eyebrow', 'home_tours_title', 'home_tours_all'],
    'home_why': ['home_why_eyebrow', 'home_why_title', 'home_why_text'] + [f'why{n}_{part}' for n in range(1, 5) for part in ('title', 'text')],
    'home_blog': ['blog_eyebrow'], 'home_contact': ['travel_enquiry_title', 'travel_enquiry_intro'],
    'tours': ['tours_page_eyebrow', 'tours_page_heading', 'tours_page_intro', 'tours_empty'],
    'tour-detail': ['tour_detail_overview', 'tour_detail_itinerary', 'tour_detail_included', 'tour_detail_excluded'],
    'about': ['about_page_eyebrow', 'about_page_heading', 'about_page_intro'],
    'contact': ['travel_enquiry_title', 'travel_enquiry_intro', 'form_submit'],
    'footer_partners': ['footer_explore', 'footer_contact', 'footer_qr', 'footer_instagram_button'],
}


def legacy_paths(key):
    from app import get_public_config, get_site_settings
    cfg = get_public_config(get_site_settings())
    theme = cfg.get('theme', {})
    if key in ('home_gallery', 'home_about_gallery'):
        values = theme.get('galleries', {}).get(key) or []
        if values:
            return values
        if key == 'home_about_gallery':
            return [theme.get('section_backgrounds', {}).get('home_about')]
    if key == 'hero':
        about = db.session.get(AboutContent, 1)
        return [theme.get('section_backgrounds', {}).get('hero') or (about.hero_image if about else None)]
    if key.startswith('tour-'):
        package = db.session.get(Package, int(key[5:]))
        return [package.image_file] if package else []
    return []


def delivery(path, width=1200):
    url = imgsrc(path)
    if urlsplit(url).hostname == 'res.cloudinary.com' and '/image/upload/' in url:
        return url.replace('/image/upload/', f'/image/upload/f_auto,q_auto,w_{width},c_limit/', 1)
    return url


def landscape_srcset(path):
    # Only public, versioned originals uploaded by Cloudinary are safe to
    # transform. Preserve external, signed, and already transformed URLs.
    if not path or not re.fullmatch(
        r'https://res\.cloudinary\.com/[\w-]+/image/upload/v\d+/[^?#\s,]+', path
    ):
        return ''
    return ', '.join(f'{delivery(path, width)} {width}w' for width in (480, 800, 1440, 1920))


def card_srcset(path):
    """Small, width-limited tour-card images without rewriting signed URLs.

    Existing CMS collection covers are delivered as our known 800px Cloudinary
    variant; remove *only that exact variant* before building the srcset.
    Other transformations, remote hosts, query strings and signed URLs are
    returned untouched by templates via their original src attribute.
    """
    if not path:
        return ''
    url = re.sub(
        r'(/image/upload/)f_auto,q_auto,w_800,c_limit/',
        r'\1', imgsrc(path), count=1,
    )
    if not re.fullmatch(
        r'https://res\.cloudinary\.com/[\w-]+/image/upload/v\d+/[^?#\s,]+', url
    ):
        return ''
    return ', '.join(f'{delivery(url, width)} {width}w' for width in (360, 640))


def public_collections(keys):
    rows = MediaCollection.query.options(joinedload(MediaCollection.items)).filter(
        MediaCollection.key.in_(keys)
    ).all()
    return {row.key: row for row in rows}


def collection_media(key, legacy=True, collections=None):
    if collections is None:
        if has_request_context() and request.endpoint == 'home' and key in ('hero', 'footer_partners'):
            if 'home_media_collections' not in g:
                g.home_media_collections = public_collections(('hero', 'footer_partners'))
            collections = g.home_media_collections
        else:
            collections = public_collections([key])
    collection = collections.get(key)
    if collection is not None:
        return [dict(id=i.id, src=delivery(i.asset.path), alt=i.asset.alt,
                     caption=i.asset.caption, credit=i.asset.credit,
                     focal_x=i.focal_x, focal_y=i.focal_y, organization=i.organization,
                     url=i.url, label=i.label, new_tab=i.new_tab)
                for i in collection.items if i.visible]
    if not legacy:
        return []
    return [dict(src=delivery(p), alt='', caption='', credit='', focal_x=50, focal_y=50)
            for p in legacy_paths(key) if p]


def gallery_settings(key):
    from app import get_public_config, get_site_settings
    raw = get_public_config(get_site_settings()).get('theme', {}).get('gallery_behavior', {}).get(key, {})
    defaults = {'autoplay': key in ('hero', 'home_gallery'), 'interval': 6000,
                'ratio': '4/3' if key.startswith('tour-') else '16/9'}
    return {name: raw.get(name) if type(raw.get(name)) is type(default) and raw.get(name) in allowed else default
            for name, default, allowed in [('autoplay', defaults['autoplay'], (True, False)),
                ('interval', 6000, (5000, 6000, 7000)), ('ratio', defaults['ratio'], ('16/9', '3/2', '4/3'))]}


def public_tour_cards(*order_by, limit=None):
    # An explicitly empty collection suppresses the legacy cover. Selecting
    # the first visible path preserves that distinction without loading albums.
    first_path = select(MediaAsset.path).join(
        MediaCollectionItem, MediaAsset.id == MediaCollectionItem.asset_id
    ).where(
        MediaCollectionItem.collection_id == MediaCollection.id,
        MediaCollectionItem.visible.is_(True),
    ).order_by(MediaCollectionItem.position, MediaCollectionItem.id).limit(1).scalar_subquery()
    query = db.session.query(Package, MediaCollection.id, first_path).outerjoin(
        MediaCollection, MediaCollection.key == literal('tour-') + cast(Package.id, String)
    ).options(load_only(
        Package.id, Package.title, Package.slug, Package.description, Package.location,
        Package.category, Package.duration, Package.price, Package.image_file,
        Package.sort_order, Package.featured,
    )).filter(Package.published.is_(True)).order_by(*order_by)
    packages, covers = [], {}
    for package, collection_id, path in query.limit(limit):
        packages.append(package)
        if collection_id is not None:
            covers[package.id] = delivery(path, 800) if path else ''
    return packages, covers


def asset_usage_batch(assets):
    """Resolve references for a page of assets with a fixed number of queries."""
    if not assets:
        return {}
    uses = {asset.id: set() for asset in assets}
    paths = {asset.path: asset.id for asset in assets}
    for asset_id, title in db.session.query(MediaCollectionItem.asset_id, MediaCollection.title).join(
            MediaCollection, MediaCollection.id == MediaCollectionItem.collection_id
    ).filter(MediaCollectionItem.asset_id.in_(uses)).all():
        uses[asset_id].add(title)
    # Include legacy and marketplace references so reused media stays protected.
    for model, fields in ((Package, ['image_file']), (AboutContent, ['hero_image']),
                         (TeamMember, ['photo_file'])):
        for field in fields:
            column = getattr(model, field)
            for (path,) in db.session.query(column).filter(column.in_(paths)).distinct():
                uses[paths[path]].add('Existing website content')
    from app import get_site_settings
    settings = get_site_settings()
    if settings:
        values = [getattr(settings, column.name) for column in SiteSettings.__table__.columns
                  if column.name != 'hero_animation_video']
        values = [value for value in values if isinstance(value, str)]
        for path, asset_id in paths.items():
            if any(path in value for value in values):
                uses[asset_id].add('Site settings')
    from marketplace_models import Provider, Service, ServiceImage
    for model in (Provider, Service, ServiceImage):
        for (path,) in db.session.query(model.image_url).filter(model.image_url.in_(paths)).distinct():
            uses[paths[path]].add('Marketplace')
    return {asset_id: sorted(labels) for asset_id, labels in uses.items()}


def asset_usage(asset):
    return asset_usage_batch([asset])[asset.id]


def filter_media_usage(query):
    usage = request.args.get('usage')
    if usage not in ('used', 'unused'):
        return query
    from app import get_site_settings
    from marketplace_models import Provider, Service, ServiceImage
    references = [db.session.query(MediaCollectionItem.id).filter(MediaCollectionItem.asset_id == MediaAsset.id).exists()]
    for model, field in ((Package, 'image_file'), (AboutContent, 'hero_image'), (TeamMember, 'photo_file'),
                         (Provider, 'image_url'), (Service, 'image_url'), (ServiceImage, 'image_url')):
        references.append(db.session.query(model.id).filter(getattr(model, field) == MediaAsset.path).exists())
    settings = get_site_settings()
    for column in SiteSettings.__table__.columns:
        if column.name == 'hero_animation_video':
            continue
        value = getattr(settings, column.name)
        if isinstance(value, str) and value:
            references.append(literal(value).contains(MediaAsset.path))
    used = or_(*references)
    return query.filter(used if usage == 'used' else ~used)


def media_page(query, order):
    """Keep the legacy list API compatible while paginating editor clients."""
    ordering = order if isinstance(order, tuple) else (order,)
    if 'page' not in request.args:
        return query.order_by(*ordering).limit(200).all(), None
    page = max(1, request.args.get('page', 1, type=int) or 1)
    page_size = min(100, max(1, request.args.get('page_size', 40, type=int) or 40))
    result = query.order_by(*ordering).paginate(page=page, per_page=page_size, error_out=False)
    return result.items, dict(page=page, pages=result.pages, total=result.total,
                              has_next=result.has_next, has_prev=result.has_prev)


def register_cms_pages(app):
    from app import add_audit, get_site_settings
    from cms_routes import cms_access_required, cms_media_required

    app.config.setdefault('CMS_COLLECTION_LIMIT', 10)
    app.jinja_env.globals.update(cms_collection_media=collection_media,
                                 cms_landscape_srcset=landscape_srcset, cms_card_srcset=card_srcset, cms_pages_nav=PAGES, cms_gallery_settings=gallery_settings)

    @app.route('/workspace/pages')
    @app.route('/workspace/pages/<page>')
    @cms_access_required
    def cms_pages(page='home'):
        if page not in PAGES:
            abort(404)
        from app import get_public_config
        config = get_public_config(get_site_settings())
        order = config.get('home', {}).get('order', ['hero', 'about', 'tours', 'why', 'blog', 'contact'])
        groups = {'hero': HOME[:2], 'about': HOME[2:3], 'tours': HOME[3:4],
                  'why': HOME[4:5], 'blog': HOME[5:6], 'contact': HOME[6:7]}
        home_sections = [entry for group in dict.fromkeys(order + list(groups)) for entry in groups.get(group, [])] + HOME[7:]
        return render_template('cms_pages.html', pages=PAGES, page=page,
                               sections=home_sections if page == 'home' else [],
                               collections=COLLECTIONS, packages=Package.query.order_by(Package.sort_order).all(),
                               settings=get_site_settings(), preview_url={'home':'/', 'tours':'/all_tours', 'tour-detail':'/all_tours', 'marketplace':'/marketplace', 'provider':'/marketplace', 'about':'/about', 'contact':'/#contact', 'footer':'/#footer'}.get(page, '/'))

    @app.route('/workspace/library')
    @cms_media_required
    def cms_library():
        return render_template('cms_library.html')

    @app.route('/workspace/media-api/content/<section>', methods=['GET', 'POST'])
    def cms_section_content(section):
        from cms_routes import cms_content_required, MAX_TEXT_LENGTHS
        from app import get_public_config
        from config_concurrency import public_config_token, public_config_token_matches
        @cms_content_required
        def handle():
            fields = CONTENT.get(section, [])
            settings = get_site_settings()
            cfg = get_public_config(settings)
            if request.method == 'POST':
                data = request.get_json() or {}
                if not public_config_token_matches(settings, data.get('token')):
                    return jsonify(error='Page content changed. Reload before saving.'), 409
                for name, value in data.get('values', {}).items():
                    if name not in fields or not isinstance(value, str) or len(value) > MAX_TEXT_LENGTHS.get(name, 20000):
                        abort(400)
                    cfg.setdefault('content', {})[name] = value.strip()
                settings.public_config_json = json.dumps(cfg, ensure_ascii=False)
                add_audit('updated', 'cms_content', section, 'Page section text')
                notify_indexnow_cms_change(section, stage_only=True)
                db.session.commit()
            def label(name):
                for prefix in ('home_about_', 'home_tours_', 'home_why_', 'tours_page_', 'about_page_', 'tour_detail_', 'hero_', 'footer_', 'contact_'):
                    if name.startswith(prefix):
                        return name[len(prefix):].replace('_', ' ').capitalize()
                return name.replace('_', ' ').capitalize()
            return jsonify(fields=[dict(name=name, label=label(name), value=cfg.get('content', {}).get(name, '')) for name in fields], token=public_config_token(settings))
        return handle()

    @app.route('/workspace/media-api/design/<section>', methods=['GET', 'POST'])
    def cms_section_design(section):
        from cms_routes import SECTION_STYLE_DEFAULTS
        from app import get_public_config
        from config_concurrency import public_config_token, public_config_token_matches

        @cms_media_required
        def handle():
            style_key = {'home_about_gallery': 'home_about', 'footer_partners': 'footer',
                         'about': 'about_header', 'contact': 'home_contact'}.get(section, section)
            defaults = SECTION_STYLE_DEFAULTS.get(style_key, {})
            fields = ['background_color', 'heading_color', 'body_color', 'eyebrow_color'] if defaults else []
            settings = get_site_settings()
            cfg = get_public_config(settings)
            styles = cfg.setdefault('theme', {}).setdefault('sections', {})
            if request.method == 'POST':
                data = request.get_json() or {}
                if not isinstance(data, dict):
                    abort(400)
                if not public_config_token_matches(settings, data.get('token')):
                    return jsonify(error='The site design changed. Reload before saving.'), 409
                values = data.get('values')
                if not fields or not isinstance(values, dict) or any(
                    name not in fields or not isinstance(value, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', value)
                    for name, value in values.items()
                ):
                    abort(400)
                styles.setdefault(style_key, {}).update(values)
                settings.public_config_json = json.dumps(cfg, ensure_ascii=False)
                add_audit('updated', 'cms_design', section, 'Section colors')
                notify_indexnow_cms_change(section, stage_only=True)
                db.session.commit()
            values = {**defaults, **styles.get(style_key, {})}
            return jsonify(fields=[dict(name=name, label=name.replace('_color', '').capitalize(), value=values[name])
                                   for name in fields], token=public_config_token(settings))
        return handle()

    @app.route('/workspace/media-api/gallery-design/<key>', methods=['GET', 'POST'])
    @cms_media_required
    def cms_gallery_design(key):
        from app import get_public_config
        from config_concurrency import public_config_token, public_config_token_matches
        if key not in ('hero', 'home_gallery'):
            if not key.startswith('tour-') or not key[5:].isdigit():
                abort(404)
            db.get_or_404(Package, int(key[5:]))
        settings = get_site_settings()
        if request.method == 'POST':
            data = request.get_json() or {}
            if not isinstance(data, dict):
                abort(400)
            if not public_config_token_matches(settings, data.get('token')):
                return jsonify(error='The site design changed. Reload before saving.'), 409
            values = data.get('values')
            if (not isinstance(values, dict) or set(values) != {'autoplay', 'interval', 'ratio'} or
                type(values.get('autoplay')) is not bool or type(values.get('interval')) is not int or
                values.get('interval') not in (5000, 6000, 7000) or values.get('ratio') not in ('16/9', '3/2', '4/3')):
                abort(400)
            cfg = get_public_config(settings)
            cfg.setdefault('theme', {}).setdefault('gallery_behavior', {})[key] = values
            settings.public_config_json = json.dumps(cfg, ensure_ascii=False)
            add_audit('updated', 'cms_gallery_design', key, 'Gallery playback and proportions')
            notify_indexnow_cms_change(key, stage_only=True)
            db.session.commit()
        return jsonify(values=gallery_settings(key), token=public_config_token(settings))

    @app.route('/workspace/media-api/assets', methods=['GET', 'POST'])
    @cms_media_required
    def cms_assets():
        if request.method == 'GET':
            query = MediaAsset.query
            term = request.args.get('q', '').strip()[:240]
            if term:
                query = query.filter(MediaAsset.title.ilike('%' + term + '%'))
            query = filter_media_usage(query)
            rows, pagination = media_page(query, (MediaAsset.created_at.desc(), MediaAsset.id.desc()))
            usage = asset_usage_batch(rows)
            items = [dict(id=a.id, version=a.version, title=a.title, src=delivery(a.path, 400),
                                 alt=a.alt, caption=a.caption, credit=a.credit,
                                 width=a.width, height=a.height, byte_size=a.byte_size,
                                 created_at=a.created_at.isoformat(), usage=usage[a.id]) for a in rows]
            return jsonify(dict(items=items, **pagination) if pagination else items)
        file = request.files.get('image')
        if not file or not file.filename:
            abort(400, 'Choose an image.')
        raw = file.stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            abort(413, 'Each photograph must be 12 MB or smaller.')
        try:
            with Image.open(io.BytesIO(raw)) as image:
                width, height = image.size
                if width * height > 40_000_000 or min(width, height) < 16:
                    raise ValueError('Use an image between 16 pixels and 40 megapixels.')
                image.verify()
            file.stream.seek(0)
            path = save_image(file)
        except (ValueError, UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            abort(400, str(exc))
        except Exception as exc:
            app.logger.exception('CMS image storage failed')
            response = jsonify(error='Upload failed. Your existing images are unchanged. Try again.')
            response.status_code = 502
            # Only password-protected staging may receive exception *types*;
            # no request data, Cloudinary response bodies, or credentials.
            if request.host == 'riburom-application-staging.dakhroo.workers.dev':
                response.headers['X-Riburom-Staging-Upload-Error-Class'] = type(exc).__name__
                if exc.__cause__ is not None:
                    response.headers['X-Riburom-Staging-Upload-Cause-Class'] = type(exc.__cause__).__name__
                if exc.__context__ is not None:
                    response.headers['X-Riburom-Staging-Upload-Context-Class'] = type(exc.__context__).__name__
                # Whitelisted reason categories, NEVER an upstream error
                # message (which could contain account or API information).
                if type(exc).__name__ == 'NotAllowed':
                    reason = str(exc).lower()
                    hints = {
                        'ip-allowlist': ('ip address' in reason or 'allowlist' in reason),
                        'restricted-key': ('api key' in reason and
                                           any(word in reason for word in ('restrict', 'permission', 'allow'))),
                        'account-policy': ('account' in reason and
                                           any(word in reason for word in ('disabled', 'suspend', 'restrict', 'allow'))),
                        'folder-policy': ('folder' in reason and
                                          any(word in reason for word in ('allow', 'restrict', 'permission'))),
                        'upload-preset': ('preset' in reason),
                        'quota': any(word in reason for word in ('quota', 'limit exceeded', 'usage limit')),
                        'signature': ('signature' in reason),
                        'geo-restriction': ('country' in reason or 'region' in reason),
                    }
                    response.headers['X-Riburom-Staging-Upload-Reason-Hints'] = ','.join(
                        key for key, matched in hints.items() if matched
                    ) or 'unclassified-provider-403'
            return response
        asset = MediaAsset(path=path, title=file.filename[:240], width=width, height=height, byte_size=len(raw))
        db.session.add(asset)
        add_audit('uploaded', 'cms_media', None, asset.title)
        db.session.commit()
        return jsonify(id=asset.id, version=asset.version, src=delivery(path, 400)), 201

    @app.route('/workspace/media-api/assets/<int:asset_id>', methods=['POST', 'DELETE'])
    @cms_media_required
    def cms_asset(asset_id):
        asset = db.get_or_404(MediaAsset, asset_id)
        affected_collection_keys = []
        if request.method != 'DELETE':
            affected_collection_keys = [
                collection.key
                for collection in MediaCollection.query.join(MediaCollectionItem)
                .filter(MediaCollectionItem.asset_id == asset.id)
                .all()
            ]
        if request.method == 'DELETE':
            from control_room_models import AssetMetadata
            if AssetMetadata.query.filter_by(asset_id=asset.id).first():
                return jsonify(error='This image has Control Room metadata. Keep its library record to preserve those details.'), 409
            if asset_usage(asset):
                return jsonify(error='This image is in use. Remove it from its collections first.'), 409
            # Keep the blob: legacy screens may still reference media outside this registry.
            # Removing a library record must never destroy website media.
            db.session.delete(asset)
        else:
            data = request.get_json() or {}
            if data.get('version') != asset.version:
                return jsonify(error='Image details changed. Reload before saving.'), 409
            for field, limit in [('title', 240), ('alt', 500), ('caption', 1000), ('credit', 500)]:
                if field in data:
                    if not isinstance(data[field], str) or len(data[field]) > limit:
                        abort(400)
                    setattr(asset, field, data[field].strip())
        add_audit('updated', 'cms_media', asset_id, 'Media library updated')
        if affected_collection_keys:
            paths = []
            for key in affected_collection_keys:
                paths.extend(public_paths_for_cms_change(key))
            if paths:
                notify_indexnow_paths(paths, stage_only=True)
        db.session.commit()
        return jsonify(ok=True, version=asset.version)

    @app.route('/workspace/media-api/collections/<key>', methods=['GET', 'POST'])
    @cms_media_required
    def cms_collection(key):
        title = COLLECTIONS.get(key)
        if key.startswith('tour-') and key[5:].isdigit():
            package = db.get_or_404(Package, int(key[5:]))
            title = package.title
        if not title:
            abort(404)
        collection = MediaCollection.query.filter_by(key=key).first()
        if request.method == 'GET':
            return jsonify(version=collection.version if collection else 0,
                           limit=app.config['CMS_COLLECTION_LIMIT'],
                           legacy=[delivery(p, 400) for p in legacy_paths(key) if p] if collection is None else [],
                           items=[dict(id=i.id, asset_id=i.asset_id, version=i.asset.version, src=delivery(i.asset.path, 400), preview_src=delivery(i.asset.path, 1200),
                                       alt=i.asset.alt, caption=i.asset.caption, credit=i.asset.credit,
                                       focal_x=i.focal_x, focal_y=i.focal_y, organization=i.organization,
                                       url=i.url, label=i.label, visible=i.visible, new_tab=i.new_tab)
                                  for i in collection.items] if collection else [])
        data = request.get_json() or {}
        if data.get('version') != (collection.version if collection else 0):
            return jsonify(error='Another editor changed this gallery. Reload before saving.'), 409
        items = data.get('items')
        if not isinstance(items, list) or len(items) > app.config['CMS_COLLECTION_LIMIT']:
            abort(400, 'Too many gallery images.')
        metadata = data.get('metadata', {})
        if not isinstance(metadata, dict):
            abort(400)
        validated = []
        for item in items:
            if not isinstance(item, dict):
                abort(400)
            asset = db.session.get(MediaAsset, item.get('asset_id'))
            if not asset:
                abort(400, 'An image is no longer in the library.')
            values = {'asset_id': asset.id}
            for field in ('focal_x', 'focal_y'):
                value = item.get(field, 50)
                if type(value) is not int or not 0 <= value <= 100:
                    abort(400)
                values[field] = value
            for field, limit in [('organization', 240), ('url', 1000), ('label', 240)]:
                value = item.get(field, '')
                if not isinstance(value, str) or len(value) > limit:
                    abort(400)
                values[field] = value.strip()
            url = urlsplit(values['url'])
            if values['url'] and (url.scheme not in ('http', 'https') or not url.netloc):
                abort(400, 'Use a complete https:// website address.')
            for field, default in [('visible', True), ('new_tab', False)]:
                if type(item.get(field, default)) is not bool:
                    abort(400)
                values[field] = item.get(field, default)
            validated.append(values)
        metadata_updates = []
        for asset_id, fields in metadata.items():
            if not isinstance(asset_id, str) or not asset_id.isdigit() or not isinstance(fields, dict):
                abort(400)
            if int(asset_id) not in {item['asset_id'] for item in validated}:
                abort(400, 'Image details must belong to this gallery.')
            asset = db.session.get(MediaAsset, int(asset_id))
            if fields.get('version') != asset.version:
                return jsonify(error='Shared image details changed. Reload before saving.'), 409
            fields = {name: value for name, value in fields.items() if name != 'version'}
            limits = {'title': 240, 'alt': 500, 'caption': 1000, 'credit': 500}
            if any(name not in limits or not isinstance(value, str) or len(value) > limits[name]
                   for name, value in fields.items()):
                abort(400)
            metadata_updates.append((asset, fields))
        for asset, fields in metadata_updates:
            for name, value in fields.items():
                setattr(asset, name, value.strip())
        if not collection:
            collection = MediaCollection(key=key, title=title)
            db.session.add(collection)
        else:
            collection.version += 1
        collection.items = [MediaCollectionItem(position=n, **values) for n, values in enumerate(validated)]
        add_audit('updated', 'cms_collection', key, f'{len(items)} gallery images')
        affected = {key}
        if metadata_updates:
            affected.update(row[0] for row in db.session.query(MediaCollection.key).join(MediaCollectionItem)
                            .filter(MediaCollectionItem.asset_id.in_([asset.id for asset, _ in metadata_updates])))
        paths = [path for collection_key in affected for path in public_paths_for_cms_change(collection_key)]
        if paths:
            notify_indexnow_paths(paths, stage_only=True)
        try:
            db.session.commit()
        except StaleDataError:
            db.session.rollback()
            return jsonify(error='Another editor saved first. Reload before saving.'), 409
        return jsonify(ok=True, version=collection.version, asset_versions={str(i.asset_id): i.asset.version for i in collection.items})

    @app.route('/workspace/media-api/hero-placement', methods=['GET', 'POST'])
    @cms_media_required
    def cms_hero_placement():
        section = PageSection.query.filter_by(page='home', key='hero').first()
        if request.method == 'GET':
            return jsonify(settings=section.settings if section else {}, version=section.version if section else 0)
        data = request.get_json() or {}
        if data.get('version') != (section.version if section else 0):
            return jsonify(error='The logo placement changed. Reload before saving.'), 409
        values = {}
        for device in ('desktop', 'tablet', 'mobile'):
            values[device] = {}
            for field, default, low, high in [('x', 50, 0, 100), ('y', 50, 0, 100), ('size', 60, 20, 90)]:
                value = data.get('settings', {}).get(device, {}).get(field, default)
                if type(value) is not int or not low <= value <= high:
                    abort(400)
                values[device][field] = value
        if not section:
            section = PageSection(page='home', key='hero')
            db.session.add(section)
        section.settings = values
        notify_indexnow_cms_change('home', stage_only=True)
        try:
            db.session.commit()
        except StaleDataError:
            db.session.rollback()
            return jsonify(error='Another editor saved first. Reload before saving.'), 409
        return jsonify(ok=True, version=section.version)

    @app.context_processor
    def cms_public_helpers():
        def placement():
            section = PageSection.query.filter_by(page='home', key='hero').first()
            return section.settings if section else {}
        return {'cms_logo_placement': placement}
