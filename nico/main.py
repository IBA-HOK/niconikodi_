import sys
import os
import re
import json
import urllib.parse
import urllib.request
import xbmc
import xbmcgui
import xbmcplugin
import xbmcaddon
import xbmcvfs

# --- アドオンの基本情報を設定 ---
ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo('id')
ADDON_NAME = ADDON.getAddonInfo('name')
HANDLE = int(sys.argv[1]) if len(sys.argv) > 1 else 0

# --- yt-dlpライブラリのインポート ---
try:
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadCancelled
except ImportError:
    xbmcgui.Dialog().notification('エラー', 'yt-dlpライブラリが見つかりません', xbmcgui.NOTIFICATION_ERROR)
    if HANDLE != 0:
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
    raise

# --- ヘルパー関数 ---
def _get_temp_path():
    """アドオンの一時フォルダへのパスを生成して返す"""
    return xbmcvfs.translatePath(os.path.join(ADDON.getAddonInfo('profile'), 'temp'))

def build_url(query_dict):
    """プラグインURLを生成する"""
    return f"{sys.argv[0]}?{urllib.parse.urlencode(query_dict)}"

def cleanup_temp_files(silent=False):
    """アドオンの一時フォルダをクリーンアップする"""
    temp_path = _get_temp_path()
    if not xbmcvfs.exists(temp_path):
        return

    try:
        dirs, files = xbmcvfs.listdir(temp_path)
        if not files:
            if not silent:
                xbmcgui.Dialog().notification('クリーンアップ', '一時ファイルはありません', xbmcgui.NOTIFICATION_INFO)
            return

        if xbmcvfs.rmdir(temp_path, True):
            xbmcvfs.mkdirs(temp_path)
            if not silent:
                xbmcgui.Dialog().notification('クリーンアップ', f'{len(files)}個の一時ファイルを削除しました', xbmcgui.NOTIFICATION_INFO)
    except Exception as e:
        xbmc.log(f"[{ADDON_ID}] Temp file cleanup error: {e}", level=xbmc.LOGERROR)
        if not silent:
            xbmcgui.Dialog().notification('エラー', f'クリーンアップ中にエラー: {e}', xbmcgui.NOTIFICATION_ERROR)

# --- ダウンロード処理 ---
def _download_video_internal(video_url):
    """ダウンロード処理の本体。成功したらファイルパス、失敗したらNoneを返す。"""
    username = ADDON.getSetting('username')
    password = ADDON.getSetting('password')
    if not username or not password:
        xbmcgui.Dialog().notification('設定エラー', 'アドオン設定でユーザー名とパスワードを設定してください', xbmcgui.NOTIFICATION_ERROR)
        return None

    ffmpeg_location = xbmcvfs.translatePath('special://home/addons/tools.ffmpeg-tools/bin/ffmpeg')
    if not xbmcvfs.exists(ffmpeg_location):
        xbmcgui.Dialog().notification('エラー', 'FFmpeg Toolsアドオンが見つかりません', xbmcgui.NOTIFICATION_ERROR)
        return None

    video_id_match = re.search(r'(sm|so|nm)\d+', video_url)
    if not video_id_match:
        xbmcgui.Dialog().notification('エラー', '無効なニコニコ動画URLです', xbmcgui.NOTIFICATION_ERROR)
        return None
    video_id = video_id_match.group(0)

    temp_path = _get_temp_path()
    if not xbmcvfs.exists(temp_path):
        xbmcvfs.mkdirs(temp_path)
    output_path = os.path.join(temp_path, f'{video_id}.mp4')

    progress_dialog = xbmcgui.DialogProgress()
    progress_dialog.create(ADDON_NAME, 'ダウンロードを準備しています...')

    def progress_hook(d):
        if progress_dialog.iscanceled():
            raise DownloadCancelled("ダウンロードがキャンセルされました")
        if d['status'] == 'downloading':
            percent = 0
            if d.get('fraction') is not None and d.get('total_bytes') is not None:
                percent = int(d['fraction'] * 100)
            line1 = f"{d.get('_percent_str', '').strip()} | {d.get('_speed_str', 'N/A')} | 残り: {d.get('_eta_str', 'N/A')}"
            progress_dialog.update(percent, line1)
        elif d['status'] == 'finished':
            progress_dialog.update(100, "ダウンロード完了")

    ydl_opts = {
        'username': username, 'password': password, 'outtmpl': output_path,
        'format': 'bestvideo+bestaudio/best', 'merge_output_format': 'mp4',
        'progress_hooks': [progress_hook], 'quiet': True, 'no_warnings': True,
        'ffmpeg_location': ffmpeg_location, 'overwrites': True,
    }

    try:
        with YoutubeDL(ydl_opts) as ydl:
            ydl.download([video_url])
        return output_path
    except DownloadCancelled as e:
        xbmcgui.Dialog().notification('キャンセル', str(e), xbmcgui.NOTIFICATION_INFO)
        return None
    except Exception as e:
        xbmcgui.Dialog().notification('エラー', f'ダウンロードに失敗: {e}', xbmcgui.NOTIFICATION_ERROR)
        xbmc.log(f"[{ADDON_ID}] Download Error: {e}", level=xbmc.LOGERROR)
        return None
    finally:
        if progress_dialog:
            progress_dialog.close()


# --- メインロジック：再生処理 ---
def play_video(video_url):
    """【統一された再生関数】ダウンロードし、再生パスをKodiに渡す"""
    # 再生終了後にファイルを削除する設定を読み込む
    keep_files = ADDON.getSettingBool('keep_files')

    file_path = _download_video_internal(video_url)

    if file_path and xbmcvfs.exists(file_path):
        play_item = xbmcgui.ListItem(path=file_path)
        xbmcplugin.setResolvedUrl(handle=HANDLE, succeeded=True, listitem=play_item)

        # ファイルを保持しない設定の場合、再生終了を待ってから削除する
        if not keep_files:
            monitor = xbmc.Monitor()
            player = xbmc.Player()
            # isPlaying()がTrueになるまで少し待つ
            for _ in range(10): # 最大2秒待つ
                if monitor.abortRequested() or player.isPlaying():
                    break
                monitor.waitForAbort(0.2)

            # 再生が終了するまで待機
            while player.isPlaying():
                if monitor.abortRequested():
                    break
                monitor.waitForAbort(1)

            # 待機ループを抜けたら（再生終了後）、ファイルを削除
            if xbmcvfs.exists(file_path):
                xbmcvfs.delete(file_path)
    else:
        xbmcplugin.setResolvedUrl(handle=HANDLE, succeeded=False, listitem=xbmcgui.ListItem())

# --- 検索機能 ---
def search_niconico(query):
    """ニコニコ動画をスナップショット検索API v2で検索する"""
    api_url = "https://snapshot.search.nicovideo.jp/api/v2/snapshot/video/contents/search"
    params = {
        'q': query, 'targets': 'title,tags', 'fields': 'contentId,title,viewCounter,thumbnailUrl,startTime',
        '_sort': '-viewCounter', '_context': ADDON_NAME, '_limit': 50
    }
    try:
        req = urllib.request.Request(f"{api_url}?{urllib.parse.urlencode(params)}")
        with urllib.request.urlopen(req) as res:
            data = json.loads(res.read().decode('utf-8'))['data']
    except Exception as e:
        xbmcgui.Dialog().notification('エラー', f'API検索に失敗: {e}', xbmcgui.NOTIFICATION_ERROR)
        return

    xbmcplugin.setPluginCategory(HANDLE, f'検索結果: {query}')
    for item in data:
        url = build_url({'action': 'play', 'video_url': f"https://www.nicovideo.jp/watch/{item['contentId']}"})
        li = xbmcgui.ListItem(item['title'])
        li.setInfo('video', {'title': item['title'], 'playcount': item['viewCounter'], 'date': item['startTime'].split('T')[0], 'mediatype': 'video'})
        li.setArt({'thumb': item.get('thumbnailUrl')})
        li.setProperty('IsPlayable', 'true')
        xbmcplugin.addDirectoryItem(HANDLE, url, li, False)
    xbmcplugin.endOfDirectory(HANDLE)

def search_danime(query):
    """dアニメストア ニコニコ支店をスナップショット検索API v2で検索する"""
    api_url = "https://snapshot.search.nicovideo.jp/api/v2/snapshot/video/contents/search"
    # パラメータは、UIの統一性を保つために既存のsearch_niconico関数を参考にし、
    # dアニメストアのフィルタリングはユーザー提供のAPI情報を基にしています。
    params = {
        'q': query,
        'targets': 'title,tags',
        'fields': 'contentId,title,viewCounter,thumbnailUrl,startTime',
        '_sort': '-viewCounter',
        '_context': ADDON_NAME,
        '_limit': 50,
    }
    # urlencodeはこのネスト構造をうまく扱えないため、フィルタ部分は手動で追加します。
    # フィルタは `filters[tagsExact][0]=dアニメストア` となります。
    full_url = f"{api_url}?{urllib.parse.urlencode(params)}&filters%5BtagsExact%5D%5B0%5D={urllib.parse.quote('dアニメストア')}"

    try:
        req = urllib.request.Request(full_url)
        with urllib.request.urlopen(req) as res:
            response = json.loads(res.read().decode('utf-8'))
            if response['meta']['status'] != 200:
                error_message = response.get('meta', {}).get('errorMessage', f"API returned status {response['meta']['status']}")
                raise Exception(error_message)
            data = response.get('data', [])

    except Exception as e:
        xbmcgui.Dialog().notification('エラー', f'dアニメ検索に失敗: {e}', xbmcgui.NOTIFICATION_ERROR)
        xbmc.log(f"[{ADDON_ID}] d Anime API Error: {e} on URL: {full_url}", level=xbmc.LOGERROR)
        return

    xbmcplugin.setPluginCategory(HANDLE, f'dアニメ検索結果: {query}')
    if not data:
        xbmcgui.Dialog().notification('検索結果', '動画が見つかりませんでした', xbmcgui.NOTIFICATION_INFO)
        xbmcplugin.endOfDirectory(HANDLE)
        return

    for item in data:
        video_url = f"https://www.nicovideo.jp/watch/{item['contentId']}"
        url = build_url({'action': 'play', 'video_url': video_url})
        li = xbmcgui.ListItem(item['title'])

        info_labels = {
            'title': item['title'],
            'mediatype': 'video'
        }
        if 'viewCounter' in item:
            info_labels['playcount'] = item['viewCounter']
        if 'startTime' in item:
            info_labels['date'] = item['startTime'].split('T')[0]

        li.setInfo('video', info_labels)

        art = {}
        if item.get('thumbnailUrl'):
            art['thumb'] = item['thumbnailUrl']
        li.setArt(art)

        li.setProperty('IsPlayable', 'true')
        xbmcplugin.addDirectoryItem(HANDLE, url, li, False)

    xbmcplugin.endOfDirectory(HANDLE)


# --- UIとルーティング ---
def show_main_menu():
    """メインメニューを表示する"""
    xbmcplugin.setPluginCategory(HANDLE, ADDON_NAME)
    xbmcplugin.addDirectoryItem(HANDLE, build_url({'action': 'search', 'target': 'niconico'}), xbmcgui.ListItem('ニコニコ動画を検索...'), True)
    xbmcplugin.addDirectoryItem(HANDLE, build_url({'action': 'search', 'target': 'danime'}), xbmcgui.ListItem('dアニメストア ニコニコ支店を検索...'), True)
    # isFolder=False にすることで、この項目が直接実行されるスクリプトだとKodiに伝える
    xbmcplugin.addDirectoryItem(HANDLE, build_url({'action': 'input_url_and_play'}), xbmcgui.ListItem('動画URLを入力して再生...'), False)
    xbmcplugin.addDirectoryItem(HANDLE, build_url({'action': 'cleanup'}), xbmcgui.ListItem('一時ファイルをクリーンアップ'), False)
    xbmcplugin.endOfDirectory(HANDLE)

def router():
    """URLパラメータに応じて処理を振り分ける"""
    params = dict(urllib.parse.parse_qsl(sys.argv[2][1:]))
    action = params.get('action')

    if action == 'play':
        play_video(params['video_url'])
    elif action == 'input_url_and_play':
        url = xbmcgui.Dialog().input('ニコニコ動画のURLを入力')
        if url:
            # 入力されたURLを再生するための特別なプラグインURLを生成
            plugin_url = build_url({'action': 'play', 'video_url': url})
            # Kodiの組み込みコマンドを使い、生成したURLを再生させる
            # これにより、検索結果からの再生と全く同じルートを辿る
            xbmc.executebuiltin(f'PlayMedia("{plugin_url}")')
    elif action == 'search':
        target_name = "ニコニコ動画" if params.get("target") == "niconico" else "dアニメストア ニコニコ支店"
        query = xbmcgui.Dialog().input(f'{target_name}の検索キーワード')
        if query:
            if params.get('target') == 'niconico':
                search_niconico(query)
            else:
                search_danime(query)
    elif action == 'cleanup':
        cleanup_temp_files()
    else:
        # アドオン起動時に一時ファイルを削除
        if not ADDON.getSettingBool('keep_files'):
            cleanup_temp_files(silent=True)
        show_main_menu()

if __name__ == '__main__':
    router()