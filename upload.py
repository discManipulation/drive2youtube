import os
import io
from datetime import datetime, timezone

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaFileUpload
from googleapiclient.errors import HttpError

DRIVE_SOURCE_FOLDER_ID = os.environ['DRIVE_SOURCE_FOLDER_ID']
SHEET_ID = os.environ['SHEET_ID']
YOUTUBE_PLAYLIST_ID = os.environ['YOUTUBE_PLAYLIST_ID']
SHEET_RANGE = 'Sheet1!A:E'  # filename, drive_file_id, status, video_id, note

creds = Credentials(
    None,
    refresh_token=os.environ['GOOGLE_REFRESH_TOKEN'],
    client_id=os.environ['GOOGLE_CLIENT_ID'],
    client_secret=os.environ['GOOGLE_CLIENT_SECRET'],
    token_uri='https://oauth2.googleapis.com/token'
)

drive = build('drive', 'v3', credentials=creds)
sheets = build('sheets', 'v4', credentials=creds)
youtube = build('youtube', 'v3', credentials=creds)


def get_sheet_rows():
    result = sheets.spreadsheets().values().get(
        spreadsheetId=SHEET_ID, range=SHEET_RANGE
    ).execute()
    values = result.get('values', [])
    if not values:
        return [], []
    header = values[0]
    rows = values[1:]
    return header, rows


def append_row(filename, file_id):
    sheets.spreadsheets().values().append(
        spreadsheetId=SHEET_ID,
        range=SHEET_RANGE,
        valueInputOption='RAW',
        insertDataOption='INSERT_ROWS',
        body={'values': [[filename, file_id, 'pending', '', '']]}
    ).execute()


def update_row_by_file_id(file_id, status=None, video_id=None, note=None):
    header, rows = get_sheet_rows()
    for i, row in enumerate(rows, start=2):  # 1行目はヘッダー
        row_dict = dict(zip(header, row))
        if row_dict.get('drive_file_id') != file_id:
            continue
        current = {
            'status': row_dict.get('status', ''),
            'video_id': row_dict.get('video_id', ''),
            'note': row_dict.get('note', ''),
        }
        if status is not None:
            current['status'] = status
        if video_id is not None:
            current['video_id'] = video_id
        if note is not None:
            current['note'] = note
        sheets.spreadsheets().values().update(
            spreadsheetId=SHEET_ID,
            range=f'Sheet1!C{i}:E{i}',
            valueInputOption='RAW',
            body={'values': [[current['status'], current['video_id'], current['note']]]}
        ).execute()
        return
    raise RuntimeError(f'drive_file_id {file_id} がシートに見つかりません')


def register_new_files():
    header, rows = get_sheet_rows()
    known_ids = {dict(zip(header, r)).get('drive_file_id') for r in rows} if header else set()

    results = drive.files().list(
        q=f"'{DRIVE_SOURCE_FOLDER_ID}' in parents and trashed=false",
        fields="files(id, name)"
    ).execute()

    for f in results.get('files', []):
        if f['id'] not in known_ids:
            append_row(f['name'], f['id'])
            print(f"新規登録: {f['name']} ({f['id']})")


def download_from_drive(file_id, filename):
    local_path = f"/tmp/{filename}"
    request = drive.files().get_media(fileId=file_id)
    with io.FileIO(local_path, 'wb') as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
    return local_path


def upload_to_youtube(local_path, title):
    media = MediaFileUpload(local_path, chunksize=10 * 1024 * 1024, resumable=True)
    request = youtube.videos().insert(
        part="snippet,status",
        body={
            "snippet": {"title": title, "description": ""},
            "status": {"privacyStatus": "unlisted"}
        },
        media_body=media
    )
    response = None
    while response is None:
        _, response = request.next_chunk()
    return response['id']


def add_to_playlist(video_id):
    youtube.playlistItems().insert(
        part="snippet",
        body={
            "snippet": {
                "playlistId": YOUTUBE_PLAYLIST_ID,
                "resourceId": {"kind": "youtube#video", "videoId": video_id}
            }
        }
    ).execute()


def process_pending():
    header, rows = get_sheet_rows()
    for row in rows:
        row_dict = dict(zip(header, row))
        if row_dict.get('status') not in ('pending', 'processing'):
            continue

        file_id = row_dict['drive_file_id']
        filename = row_dict['filename']
        local_path = None

        try:
            update_row_by_file_id(file_id, status='processing')

            local_path = download_from_drive(file_id, filename)
            video_id = upload_to_youtube(local_path, filename)
            add_to_playlist(video_id)

            update_row_by_file_id(file_id, status='done', video_id=video_id)
            print(f"完了: {filename} -> {video_id}")

        except HttpError as e:
            if e.resp.status == 404:
                update_row_by_file_id(
                    file_id, status='error',
                    note='Driveにファイルが見つかりません'
                )
                print(f"エラー(恒久): {filename} が見つかりません")
            else:
                print(f"エラー(次回リトライ): {filename} - {e}")
        except Exception as e:
            print(f"エラー(次回リトライ): {filename} - {e}")
        finally:
            if local_path and os.path.exists(local_path):
                os.remove(local_path)


if __name__ == '__main__':
    register_new_files()
    process_pending()
