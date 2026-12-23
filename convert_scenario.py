import io
import os
import re
import base64
import argparse
import logging
from urllib.parse import urlparse, parse_qs

import cssutils
from bs4 import BeautifulSoup
from PIL import Image

HEADER_TAGS = ['h1', 'h2', 'h3', 'h4', 'h5', 'h6']
LINE_BREAK = '\ue000'
MIN_IMG_HEIGHT = 15
MAX_IMG_SIZE = 640
JPEG_QUALITY = 85

def extract_css_styles(soup):
    cssutils.log.setLevel(logging.CRITICAL)
    styles = soup.find_all('style')
    css_classes = {}
    for style in styles:
        css_sheet = cssutils.parseString(style.encode_contents())
        for rule in css_sheet:
            if rule.type == rule.STYLE_RULE:
                style = cssutils.css.CSSStyleDeclaration(cssText=rule.style.cssText)
                for property in ['font-weight', 'font-style', 'text-decoration']:
                    style_str = ''
                    if property == 'font-weight' and style[property] == '700':
                        style_str = 'bold'
                    if property == 'font-style' and style[property] == 'italic':
                        style_str = 'italic'
                    if property == 'text-decoration' and style[property] == 'underline':
                        style_str = 'underline'
                    if style_str:
                        if style_str in css_classes:
                            css_classes[style_str].add(rule.selectorText.replace('.', ''))
                        else:
                            css_classes[style_str] = set([rule.selectorText.replace('.', '')])
    if 'bold' not in css_classes:
        css_classes['bold'] = set()
    if 'italic' not in css_classes:
        css_classes['italic'] = set()
    return css_classes

def replace_newline(text):
    text = text.replace('\n', ' ')
    text = re.sub(r'\s([,.;?!])', r'\1', text) # remove space before punctuation
    text = re.sub(r'\(\s*', '(', text) # remove space after opening parenthesis
    text = re.sub(r'\s*\)', ')', text) # remove space before opening parenthesis
    text = text.strip()
    return text

def highlight_text(text, markup):
    if LINE_BREAK in text:
        lines = text.split(LINE_BREAK)
        return LINE_BREAK.join(highlight_text(line, markup) if line.strip() else line for line in lines)
    stripped_text = text.strip()
    leading_spaces = text[:len(text) - len(text.lstrip())]
    trailing_spaces = text[len(text.rstrip()):]
    out = f'{leading_spaces}{markup}{stripped_text}{markup}{trailing_spaces}'
    return out

def is_decorative_line(img):
    match = re.search(r'(?<![\w-])height:\s*([\d.]+)px', img.get('style', ''))
    return match is not None and float(match.group(1)) < MIN_IMG_HEIGHT

def encode_image(img, **options):
    out = io.BytesIO()
    img.save(out, optimize=True, **options)
    return out.getvalue()

def compress_image(img_data):
    img = Image.open(io.BytesIO(img_data))
    if img.mode not in ('L', 'RGB'):
        img = img.convert('RGBA')
        if img.getchannel('A').getextrema()[0] == 255: # no transparency
            img = img.convert('RGB')
    img.thumbnail((MAX_IMG_SIZE, MAX_IMG_SIZE), Image.Resampling.LANCZOS)
    png_data = encode_image(img, format='PNG')
    if img.mode == 'RGBA': # JPEG does not support transparency
        return png_data, 'png'
    jpg_data = encode_image(img, format='JPEG', quality=JPEG_QUALITY)
    if len(jpg_data) < len(png_data):
        return jpg_data, 'jpg'
    return png_data, 'png'

def is_single_line(element):
    return element.find_parent(HEADER_TAGS + ['li', 'a']) or element.find_parent('p', class_='title')

def replace_line_breaks(soup):
    for br in soup.find_all('br'):
        br.replace_with(' ' if is_single_line(br) else LINE_BREAK)

def remove_google_redirect(url):
    parsed = urlparse(url)
    if parsed.netloc == 'www.google.com' and parsed.path == '/url':
        target = parse_qs(parsed.query).get('q')
        if target:
            url = target[0]
            for char in ' |[]': # these chars break Wikidot links, so escape them
                url = url.replace(char, f'%{ord(char):02X}')
    return url

def anchor_name(element_id):
    return re.sub(r'[^A-Za-z0-9_-]', '-', element_id)

def insert_anchors(soup):
    link_ids = {a['href'][1:] for a in soup.find_all('a', href=re.compile('^#.'))}
    targets = soup.find_all(id=lambda element_id: element_id in link_ids)
    for target in targets:
        anchor = f'[[# {anchor_name(target["id"])}]]'
        header = target if target.name in HEADER_TAGS else target.find_parent(HEADER_TAGS)
        if header:
            newline = '' if header.find_parent('td') else '\n'
            header.insert_before(anchor + newline)
        else:
            next_tag = target.find_next_sibling(lambda tag: tag.name != 'a')
            starts_block = target.parent.name == 'body' and next_tag and next_tag.name != 'p'
            target.insert_before(anchor + ('\n' if starts_block else ''))
    return {target['id'] for target in targets}

def convert_internal_link(link_id, text, anchor_ids):
    text = re.sub(r'\xa0{4,}\d+$', '', text)
    if link_id.startswith('ftnt'):
        text = text.replace('[', '(').replace(']', ')')
    if not text.strip() or link_id not in anchor_ids or re.search(r'[\[\]]', text):
        return text
    return f'[#{anchor_name(link_id)} {text.strip()}]'

def convert_table_cell(text):
    lines = []
    item_number = 0
    for line in re.split(f'[\n{LINE_BREAK}]', text):
        line = line.strip()
        if not line or line == '----':
            continue
        if line.startswith('# '):
            item_number += 1
            line = f'{item_number}. {line[2:]}'
        else:
            item_number = 0
            if line.startswith('* '):
                line = f'• {line[2:]}'
        lines.append(line)
    return ' _\n'.join(lines) or ' '

def convert_table(table):
    text = ''
    covered_rows = {} # column -> number of following rows covered by a vertically merged cell
    for tr in table.find_all('tr'):
        text += '||'
        column = 0
        for td in tr.find_all('td') + [None]:
            while covered_rows.get(column, 0) > 0:
                text += ' ||'
                covered_rows[column] -= 1
                column += 1
            if td is None:
                break
            colspan = int(td.get('colspan', 1))
            text += '||' * (colspan - 1) + convert_table_cell(td.get_text()) + '||'
            for _ in range(colspan):
                covered_rows[column] = int(td.get('rowspan', 1)) - 1
                column += 1
        text += '\n'
    return text

def soup_to_wikidot(soup, img_prefix=''):
    css_classes = extract_css_styles(soup)
    soup = soup.body

    replace_line_breaks(soup)
    anchor_ids = insert_anchors(soup)

    # handle headers
    for header in soup.find_all(HEADER_TAGS):
        level = int(header.name[1])
        # move images out of the header
        newline = '' if header.find_parent('td') else '\n\n'
        for img in header.find_all('img'):
            header.insert_before(newline, img.extract(), newline)
        text = header.get_text().strip()
        if text and header.find_parent('td'):
            header.replace_with(highlight_text(text, '**') + '\n')
        elif text:
            header.replace_with('+' * (level + 1) + ' ' + text + '\n')
        else:
            header.replace_with('\n')

    for title in soup.find_all('p', class_='title'):
        if not title.find_parent('td'):
            for img in title.find_all('img'):
                title.insert_before('\n\n', img.extract(), '\n\n')

    # handle links
    for a in soup.find_all('a'):
        if not 'href' in a.attrs:
            continue
        url = a['href']
        text = a.get_text().strip()
        if url.startswith('#'):
            text = convert_internal_link(url[1:], text, anchor_ids)
        else:
            text = f'[[[{remove_google_redirect(url)} | {text}]]]'
        a.replace_with(text)

    # handle images
    images = []
    for i, img in enumerate(soup.find_all('img')):
        text = ''
        if 'src' in img.attrs and not is_decorative_line(img):
            url = img['src']
            if url.startswith('data'):
                _, encoded = url.split(',', 1)
                img_data, img_format = compress_image(base64.b64decode(encoded))
                img_name = f'{img_prefix}_{i}.{img_format}'
                images.append((img_name, img_data))
                url = img_name
            text = f'[[image {url} size="medium"]]'
            if not is_single_line(img):
                text = f'{LINE_BREAK}{text}{LINE_BREAK}'
        img.replace_with(text)

    # handle stylized text
    for span in soup.find_all('span'):
        text = span.get_text()
        if not text:
            continue
        classes = set()
        if 'class' in span.attrs:
            classes = set(span['class'])
        if css_classes['bold'] & classes:
            text = highlight_text(text, '**')
        if css_classes['italic'] & classes:
            text = highlight_text(text, '//')
        span.replace_with(text)

    # handle unordered lists
    for ul in soup.find_all('ul'):
        text = ''
        for li in ul.find_all('li'):
            text += '* ' + replace_newline(li.get_text()) + '\n'
        ul.replace_with(text)

    # handle ordered lists
    for ol in soup.find_all('ol'):
        text = ''
        for li in ol.find_all('li'):
            text += '# ' + replace_newline(li.get_text()) + '\n'
        ol.replace_with(text)


    for p in soup.find_all('p'):
        classes = set(p['class'])
        text = p.get_text().strip()
        text = replace_newline(text) + '\n\n'
        if 'title' in classes and p.find_parent('td'):
            if text.strip() and '**' not in text:
                text = highlight_text(text, '**')
        elif 'title' in classes and text.strip():
            text = '+ ' + text
        p.replace_with(text)

    # handle horizontal rules/page breaks
    for hr in soup.find_all('hr'):
        hr.replace_with('\n\n----\n\n')

    # handle tables
    for table in soup.find_all('table'):
        table.replace_with(convert_table(table))

    wikidot = soup.get_text()
    wikidot = re.sub(r'(?<=\S)\xa0+(?=\S)', ' ', wikidot)
    wikidot = re.sub(r'\xa0+ [ \xa0]*| +\xa0[ \xa0]*', ' ', wikidot)
    wikidot = re.sub(rf'[ \xa0]*{LINE_BREAK}[ \xa0]*', '\n', wikidot)
    # clean up
    wikidot = re.sub(r'^\s*$', '', wikidot, flags=re.MULTILINE)
    wikidot = re.sub(r'\n\n\n*', '\n\n', wikidot)
    return wikidot, images

def append_credits(wikidot, title, author, year, url):
    wikidot += f'\n++ Credits\n{title} was written by {author} for the {year} Shotgun Scenario contest.\nSource: {url}'
    return wikidot

def convert_html(html_path, out_path, credits_data=None, img_prefix=''):
    html = open(html_path).read()
    soup = BeautifulSoup(html, 'lxml')
    wikidot, images = soup_to_wikidot(soup, img_prefix=img_prefix)
    if credits_data is not None:
        title, author, year, url = credits_data
        wikidot = append_credits(wikidot, title, author, year, url)
    with open(out_path, 'w') as wikidot_file:
        wikidot_file.write(wikidot)
    if images:
        out_dir = os.path.dirname(out_path)
        for img_name, img_data in images:
            img_path = f'{out_dir}/{img_name}'
            with open(img_path, 'wb') as img_file:
                img_file.write(img_data)

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('html_file')
    parser.add_argument('out_file')
    args = parser.parse_args()

    convert_html(args.html_file, args.out_file)

