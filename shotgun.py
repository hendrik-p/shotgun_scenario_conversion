import os
import re
import json
import time
import argparse
import unicodedata

import requests
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException

from download_scenarios import get_scenario_list_from_contest_doc, download_google_doc_html
from convert_scenario import convert_html

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
WIKI_URL = 'https://fairfieldproject.wikidot.com'
WIKI_TAG = 'shotgun_scenario'
MAX_PAGE_NAME_LENGTH = 60 # longer page names get truncated by Wikidot

def year_dir(year):
    return f'{SCRIPT_DIR}/scenarios/{year}'

def read_tsv(path):
    with open(path) as tsv_file:
        return [line.rstrip('\n').split('\t') for line in tsv_file if line.strip()]

def write_tsv(path, rows):
    with open(path, 'w') as tsv_file:
        for row in rows:
            tsv_file.write('\t'.join(row) + '\n')

def load_scenarios(year):
    # name, title, url, author, teaser
    return read_tsv(f'{year_dir(year)}/scenarios.tsv')

def load_pages(year):
    # name, page, status
    path = f'{year_dir(year)}/pages.tsv'
    if not os.path.exists(path):
        return {}
    return {name: (page, status) for name, page, status in read_tsv(path)}

def save_pages(year, pages):
    write_tsv(f'{year_dir(year)}/pages.tsv', [(name, page, status) for name, (page, status) in pages.items()])

def scenario_name(title):
    name = title.lower().replace(' ', '_')
    return re.sub(r'\W+', '', name)

def page_name(title):
    # same rules as Wikidot, except that colons are replaced, because Wikidot interprets them as categories
    name = unicodedata.normalize('NFKD', title).encode('ascii', 'ignore').decode().lower()
    name = re.sub(r"['’]", '', name)
    name = re.sub(r'[^a-z0-9]+', '-', name)
    return name[:MAX_PAGE_NAME_LENGTH].strip('-')

def page_exists(page):
    time.sleep(0.5) # be nice to the wiki
    response = requests.get(f'{WIKI_URL}/{page}')
    if response.status_code == 404:
        return False
    response.raise_for_status()
    return True

def find_free_page_name(name, title, year, taken):
    base = page_name(title) or name.replace('_', '-')
    for page in [base, f'{base}-{year}']:
        if page not in taken and not page_exists(page):
            return page
    return None

def image_paths(markdown_path):
    # only upload the images used by the page, ignores leftovers of earlier conversions
    markdown_dir = os.path.dirname(markdown_path)
    text = open(markdown_path).read()
    paths = []
    for img_name in re.findall(r'\[\[image (\S+) ', text):
        path = f'{markdown_dir}/{img_name}'
        if '://' not in img_name and os.path.exists(path):
            paths.append(path)
    return paths

def download(args):
    out_dir = year_dir(args.year)
    tsv_path = f'{out_dir}/scenarios.tsv'
    if os.path.exists(tsv_path) and not args.force:
        print(f'{tsv_path} already exists, it might contain manual fixes. Use --force to overwrite it.')
        return
    os.makedirs(f'{out_dir}/html', exist_ok=True)
    rows = []
    failed = []
    for title, url, author, teaser in get_scenario_list_from_contest_doc(args.contest_doc):
        name = scenario_name(title)
        print(f'Downloading scenario {name}')
        html = download_google_doc_html(url)
        if html is None:
            failed.append(title)
            continue
        with open(f'{out_dir}/html/{name}.html', 'w') as html_file:
            html_file.write(html)
        rows.append((name, title, url, author, teaser))
    write_tsv(tsv_path, rows)
    print(f'Downloaded {len(rows)} scenarios. Check the metadata in {tsv_path} before converting.')
    if failed:
        print('Failed to download:\n' + '\n'.join(failed))

def convert(args):
    out_dir = year_dir(args.year)
    os.makedirs(f'{out_dir}/markdown', exist_ok=True)
    for name, title, url, author, teaser in load_scenarios(args.year):
        print(f'Converting {name}')
        credits_data = (title, author, args.year, url)
        convert_html(f'{out_dir}/html/{name}.html', f'{out_dir}/markdown/{name}.wd', credits_data=credits_data, img_prefix=name)

def start_browser():
    with open(f'{SCRIPT_DIR}/config.json') as json_file:
        config = json.load(json_file)
    options = Options()
    options.binary_location = config['firefox_bin']
    service = Service(executable_path=config['gecko_bin'])
    driver = webdriver.Firefox(options=options, service=service)

    driver.get(WIKI_URL)
    driver.find_element(By.CLASS_NAME, 'login-status-sign-in').click()
    handles = driver.window_handles
    driver.switch_to.window(handles[1])
    WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.NAME, 'login')))
    driver.find_element(By.NAME, 'login').send_keys(config['username'])
    driver.find_element(By.NAME, 'password').send_keys(config['password'])
    driver.find_element(By.XPATH, '//button').click()
    driver.switch_to.window(handles[0])
    return driver

def wait_for(driver, element_id, timeout=10):
    WebDriverWait(driver, timeout).until(EC.presence_of_element_located((By.ID, element_id)))
    return driver.find_element(By.ID, element_id)

def create_page(driver, page, title, text):
    driver.get(f'{WIKI_URL}/{page}')
    wait_for(driver, 'create-it-now-link')
    driver.find_element(By.XPATH, '//ul[@id="create-it-now-link"]/li/a').click()
    title_field = wait_for(driver, 'edit-page-title')
    title_field.clear()
    title_field.send_keys(title)
    text_area = driver.find_element(By.ID, 'edit-page-textarea')
    text_area.clear()
    text_area.send_keys(text)
    driver.find_element(By.ID, 'edit-save-button').click()
    time.sleep(5)

def upload_image(driver, img_path):
    driver.refresh()
    wait_for(driver, 'files-button').click()
    wait_for(driver, 'show-upload-button').click()
    wait_for(driver, 'upload-userfile').send_keys(img_path)
    driver.find_element(By.XPATH, '//input[@type="button" and @value="Upload"]').click()
    time.sleep(1)
    WebDriverWait(driver, 60).until(EC.invisibility_of_element_located((By.ID, 'odialog-container')))
    time.sleep(1)

def add_tag(driver, tag):
    driver.refresh()
    # the button is not always visible, so click it via JavaScript
    driver.execute_script('arguments[0].click()', wait_for(driver, 'tags-button'))
    tags_input = wait_for(driver, 'page-tags-input')
    tags = tags_input.get_attribute('value').split()
    if tag in tags:
        return
    tags_input.clear()
    # Enter submits the tag form, this does not depend on the label of the save button
    tags_input.send_keys(' '.join(tags + [tag]) + Keys.ENTER)
    # the page reloads after saving, wait until the tag is shown
    tag_link = f'//div[@class="page-tags"]//a[text()="{tag}"]'
    try:
        WebDriverWait(driver, 30).until(EC.presence_of_element_located((By.XPATH, tag_link)))
    except TimeoutException:
        # the wiki is sometimes slow, the tag might be saved without the page being reloaded yet
        driver.refresh()
        WebDriverWait(driver, 30).until(EC.presence_of_element_located((By.XPATH, tag_link)))

def write_index(year, scenarios, pages):
    lines = [f'++ {year}']
    for name, title, url, author, teaser in scenarios:
        if pages.get(name, (None, None))[1] == 'done':
            link_text = title.replace('[', '(').replace(']', ')').replace('|', '/')
            lines.append(f'# [[[{pages[name][0]} | {link_text}]]] by {author} - {teaser}')
    with open(f'{year_dir(year)}/index.wd', 'w') as index_file:
        index_file.write('\n'.join(lines) + '\n')

def write_database_tsv(year, scenarios, pages):
    # format of the bulk upload of the DG scenario database: title, url, teaser, author, year, category, tags
    rows = []
    for name, title, url, author, teaser in scenarios:
        if pages.get(name, (None, None))[1] == 'done':
            rows.append((title, f'{WIKI_URL}/{pages[name][0]}', teaser, author, str(year), 'Shotgun', ''))
    write_tsv(f'{year_dir(year)}/database.tsv', rows)

def upload(args):
    out_dir = year_dir(args.year)
    scenarios = load_scenarios(args.year)
    pages = load_pages(args.year)

    pending = [name for name, (page, status) in pages.items() if status != 'done']
    if pending:
        print('The upload of these pages was interrupted, check them on the wiki and fix or delete them:')
        for name in pending:
            print(f'{WIKI_URL}/{pages[name][0]}')
        print(f'Then set their status in {out_dir}/pages.tsv to "done" or remove their lines.')
        return

    driver = None if args.dry_run else start_browser()
    taken = {page for page, status in pages.values()}
    try:
        for name, title, url, author, teaser in scenarios:
            if name in pages:
                continue
            page = find_free_page_name(name, title, args.year, taken)
            if page is None:
                print(f'No free page name for {title}, skipped')
                continue
            taken.add(page)
            markdown_path = f'{out_dir}/markdown/{name}.wd'
            img_paths = image_paths(markdown_path)
            print(f'{WIKI_URL}/{page} ({len(img_paths)} images)')
            if args.dry_run:
                continue
            # mark as pending first, so an interrupted upload is noticed in the next run
            pages[name] = (page, 'pending')
            save_pages(args.year, pages)
            create_page(driver, page, title, open(markdown_path).read())
            for img_path in img_paths:
                print(f'uploading image {img_path}')
                upload_image(driver, img_path)
            add_tag(driver, WIKI_TAG)
            pages[name] = (page, 'done')
            save_pages(args.year, pages)
    finally:
        if driver is not None:
            driver.quit()
            write_index(args.year, scenarios, pages)
            write_database_tsv(args.year, scenarios, pages)
            print(f'Wrote {out_dir}/index.wd and {out_dir}/database.tsv')

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Archive the scenarios of a Shotgun Scenario contest on the Fairfield Project wiki.')
    subparsers = parser.add_subparsers(required=True)

    download_parser = subparsers.add_parser('download', help='download the scenarios listed in the contest document')
    download_parser.add_argument('--contest-doc', required=True)
    download_parser.add_argument('--force', action='store_true', help='overwrite an existing scenarios.tsv')
    download_parser.set_defaults(func=download)

    convert_parser = subparsers.add_parser('convert', help='convert the downloaded scenarios to Wikidot markup')
    convert_parser.set_defaults(func=convert)

    upload_parser = subparsers.add_parser('upload', help='create the wiki pages, then write the index section and the database TSV')
    upload_parser.add_argument('--dry-run', action='store_true', help='only show the page names, do not change the wiki')
    upload_parser.set_defaults(func=upload)

    for subparser in [download_parser, convert_parser, upload_parser]:
        subparser.add_argument('--year', required=True, type=int)

    args = parser.parse_args()
    args.func(args)
