"""Validated operational input while preserving established public package fields."""
import re
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace


_TOUR_RATE = re.compile(
    r'(?:from\s+)?(?:(?:₹|INR|Rs\.?)\s*)?'
    r'(?P<number>[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})*,[0-9]{3})'
    r'(?:\.(?P<paise>[0-9]{1,2}))?'
    r'(?:\s*(?:(?:/|per)\s*)?(?P<unit>person|pax|group))?',
    re.IGNORECASE,
)


def format_tour_price(value):
    """Return the public price and whether it can use a starting-price label."""
    text = (value or '').strip()
    match = _TOUR_RATE.fullmatch(text)
    if not match:
        return ('Price on request' if text.casefold() == 'price on request' else text, False)

    rupees = str(int(match['number'].replace(',', '')))
    if len(rupees) > 3:
        head, tail = rupees[:-3], rupees[-3:]
        rupees = re.sub(r'\B(?=(?:[0-9]{2})+$)', ',', head) + ',' + tail
    paise = (match['paise'] or '').ljust(2, '0')
    amount = f'₹{rupees}' if paise == '00' else f'₹{rupees}.{paise}'
    unit = (match['unit'] or '').lower()
    basis = {'pax': 'per person', 'person': 'per person', 'group': 'per group'}
    return ' '.join(part for part in (amount, basis.get(unit)) if part), True


_TOUR_NAMES = (
    'RI BUROM', 'UNESCO', 'SEO', 'Meghalaya', 'Shillong', 'Guwahati', 'Assam', 'India',
    'Khasi', 'Jaintia', 'Garo', 'Sohra', 'Cherrapunji', 'Mawlyngbna', 'Nongriat',
    'Mawlynnong', 'Dawki', 'Shnongpdeng', 'Jakrem', 'Mawkyrwat', 'Umiam',
    'Nohkalikai', 'Mawsmai', 'Arwah', 'Dainthlen', 'Laitlum', 'Nartiang', 'PhePhe',
    'Krang Suri', 'Jaintia Hills', 'Khasi Hills', 'Garo Hills', 'Double Decker Living Root Bridge',
    'East Khasi Hills', 'West Khasi Hills', 'West Jaintia Hills', 'East Jaintia Hills',
)
_TOUR_CASE = {name.lower(): name for name in _TOUR_NAMES}
_TOUR_NAME_RE = re.compile(
    r'\b(?:' + '|'.join(re.escape(name) for name in sorted(_TOUR_CASE, key=len, reverse=True)) + r')\b'
)
_DAY_RE = re.compile(
    r'^day\s*(\d{1,3}(?:\s*(?:[-\u2013]|&|to)\s*\d{1,3})?)(?=$|[\s.:\-\u2013\u2014])'
    r'\s*([.:\-\u2013\u2014]?)\s*(.*)$', re.I,
)
_BULLET_RE = re.compile(r'^(?:[\u2022\u25cf\u25aa]\s*|[-*]\s+)')
_STAY_HEADING = re.compile(r'^overnight(?: stay)?\s*:?$', re.I)
_STAY_VALUE = re.compile(r'^overnight(?: stay)?(?:\s*:\s*|\s+(?:in|at)\s+)(.+)$', re.I)
_ITINERARY_HEADINGS = {
    'activities', 'adventure activities', 'attractions', 'drop at', 'en-route', 'sightseeing',
}


def format_tour_title(value):
    title = (value or '').strip().lower()
    title = _TOUR_NAME_RE.sub(lambda match: _TOUR_CASE[match.group()], title)
    # A leading number already starts the sentence.
    return re.sub(r'^([^\w]*)([^\W\d_])', lambda match: match[1] + match[2].upper(), title)


def _itinerary_lines(value):
    # Old pasted itineraries often put the bullet on its own line.
    lines = []
    pending_bullet = False
    for line in (value or '').splitlines():
        line = line.strip()
        if line in ('\u2022', '\u25cf', '\u25aa', '-', '*'):
            pending_bullet = True
            continue
        if not line:
            if lines and not pending_bullet and lines[-1]:
                lines.append('')
            continue
        bullet = _BULLET_RE.match(line)
        if bullet or (pending_bullet and not _DAY_RE.fullmatch(line)):
            line = '- ' + (line[bullet.end():] if bullet else line).strip()
        pending_bullet = False
        lines.append(line)
    return lines


def _itinerary_day(number, separator, title, lines):
    lines = list(lines)
    while lines and not lines[-1]:
        lines.pop()
    if not title and not separator and lines:
        first = lines[0]
        if (0 < len(first) <= 160 and not first.startswith('- ') and not first.endswith(('.', ':'))
                and first.casefold() not in _ITINERARY_HEADINGS and not _STAY_HEADING.fullmatch(first)
                and not _STAY_VALUE.fullmatch(first)):
            title = lines.pop(0)
    stay = ''
    if lines:
        final_line = lines[-1].removeprefix('- ')
        match = _STAY_VALUE.fullmatch(final_line)
        if match:
            stay = match[1]
            lines.pop()
        elif len(lines) >= 2 and _STAY_HEADING.fullmatch(lines[-2]):
            stay = final_line
            del lines[-2:]
    return dict(number=number, title=title, details='\n'.join(lines).strip(), stay=stay)


def parse_tour_itinerary(value):
    overview, days, current = [], [], None
    for line in _itinerary_lines(value):
        marker = _DAY_RE.fullmatch(line)
        if marker:
            if current:
                days.append(_itinerary_day(*current))
            current = (marker[1], marker[2], marker[3], [])
        elif current:
            current[3].append(line)
        else:
            overview.append(line)
    if current:
        days.append(_itinerary_day(*current))
    return dict(overview='\n'.join(overview).strip(), days=days)


def itinerary_blocks(value):
    """Render pasted lists and known section labels as readable content."""
    blocks = []
    for line in _itinerary_lines(value):
        if not line:
            continue
        if line.startswith('- '):
            if not blocks or blocks[-1]['kind'] != 'list':
                blocks.append(dict(kind='list', items=[]))
            blocks[-1]['items'].append(line[2:])
        else:
            kind = 'heading' if line.rstrip(':').casefold() in _ITINERARY_HEADINGS else 'text'
            blocks.append(dict(kind=kind, text=line))
    return blocks


def _itinerary_form(form):
    fields = [form.getlist(field) for field in ('itinerary_title', 'itinerary_details', 'itinerary_stay')]
    days = [
        dict(number=str(number), title=title.strip(),
             details='\n'.join(details.strip().splitlines()), stay=stay.strip())
        for number, (title, details, stay) in enumerate(zip(*fields), 1)
    ]
    overview = '\n'.join(form.get('itinerary_overview', '').strip().splitlines())
    return dict(overview=overview, days=days)


def _format_itinerary_input(form, existing):
    lengths = {len(form.getlist(field)) for field in ('itinerary_title', 'itinerary_details', 'itinerary_stay')}
    if len(lengths) != 1 or next(iter(lengths)) > 365:
        raise ValueError('Check the itinerary day fields before saving.')
    itinerary = _itinerary_form(form)
    days = [day for day in itinerary['days'] if day['title'] or day['details'] or day['stay']]
    for day in days:
        if any(char in day['title'] or char in day['stay'] for char in ('\n', '\r')):
            raise ValueError('Keep each day title and overnight stay on one line.')

    def write(entry, original_days=()):
        parts = [entry['overview']]
        for index, day in enumerate(entry['days'], 1):
            number = original_days[index - 1]['number'] if original_days else index
            sections = [f"Day {number}: {day['title']}".rstrip(), day['details']]
            if day['stay']:
                sections.append("Overnight: " + day['stay'])
            parts.append('\n'.join(section for section in sections if section))
        return '\n\n'.join(part for part in parts if part)

    itinerary['days'] = days
    value = write(itinerary)
    if existing:
        original = parse_tour_itinerary(existing)
        if value == write(original):
            return existing
        if len(original['days']) == len(days):
            return write(itinerary, original['days'])
    return value


def editor_draft(package, form):
    values = {key: form.get(key, getattr(package, key, '') or '') for key in
              ('title', 'description', 'location', 'duration', 'price', 'category', 'best_season', 'difficulty', 'itinerary', 'included', 'excluded', 'sort_order')}
    values.update({key: getattr(package, key, None) for key in ('id', 'slug', 'image_file', 'pdf_file', 'updated_at')})
    values.update(published=bool(form.get('published')), featured=bool(form.get('featured')))
    if 'itinerary_builder' in form:
        values['itinerary_editor'] = _itinerary_form(form)
    return SimpleNamespace(**values)


def editor_values(package):
    price = (package.price or '') if package else ''
    match = re.fullmatch(r'(?:₹\s*)?([\d,]+(?:\.\d{1,2})?)(?:\s*(?:/|per)\s*(person|group|pax))?', price, re.I)
    duration = re.fullmatch(r'(\d+)\s*(?:N|Nights?)\s*[/· ]+\s*(\d+)\s*(?:D|Days?)', (package.duration or '') if package else '', re.I)
    return dict(price_amount=match.group(1).replace(',', '') if match else '',
                price_basis='group' if match and (match.group(2) or '').lower() == 'group' else 'person',
                price_mode='amount' if match else 'request' if not price or price.lower() == 'price on request' else 'legacy',
                nights=duration.group(1) if duration else '', days=duration.group(2) if duration else '')


def package_input(form, existing_itinerary=None):
    values = {key: (form.get(key) or '').strip() for key in
              ('title', 'description', 'location', 'duration', 'price', 'category', 'best_season', 'difficulty', 'itinerary', 'included', 'excluded')}
    if 'itinerary_builder' in form:
        values['itinerary'] = _format_itinerary_input(form, existing_itinerary)
    if not values['title'] or not values['description']:
        raise ValueError('Package name and overview are required.')
    limits = dict(title=200, location=200, duration=100, price=100, category=100, best_season=200, difficulty=50,
                  description=10000, itinerary=20000, included=10000, excluded=10000)
    if any(len(values[key]) > limit for key, limit in limits.items()):
        raise ValueError('A package field is too long. Shorten it before saving.')
    if 'price_mode' in form:
        mode = form.get('price_mode')
        if mode == 'request':
            values['price'] = 'Price on request'
        elif mode == 'amount':
            try:
                amount = Decimal(form.get('price_amount', ''))
                if not amount.is_finite() or amount <= 0 or amount > 999999999 or amount.as_tuple().exponent < -2:
                    raise ValueError
            except (InvalidOperation, ValueError):
                raise ValueError('Enter a positive starting price with up to two decimal places.')
            basis = form.get('price_basis')
            if basis not in ('person', 'group'):
                raise ValueError('Choose per person or per group pricing.')
            values['price'] = f'₹ {amount:,.2f} per {basis}'
        elif mode != 'legacy':
            raise ValueError('Choose a pricing option.')
    if form.get('days') or form.get('nights'):
        try:
            days, nights = int(form.get('days', '')), int(form.get('nights', ''))
            if not 1 <= days <= 365 or not 0 <= nights <= 364 or days != nights + 1:
                raise ValueError
        except ValueError:
            raise ValueError('Duration must have one more day than nights, up to 365 days.')
        values['duration'] = f'{nights} Nights / {days} Days'
    try:
        values['sort_order'] = int(form.get('sort_order') or 0)
    except ValueError:
        raise ValueError('Sort order must be a whole number.')
    return values


def readiness(package):
    return [label for field, label in (('location', 'destination'), ('duration', 'duration'), ('price', 'price'),
            ('itinerary', 'itinerary'), ('included', 'inclusions'), ('excluded', 'exclusions')) if not getattr(package, field, None)]
