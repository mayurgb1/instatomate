"""Google Drive v3 access via a service account."""
from __future__ import annotations

import io
import logging

log = logging.getLogger(__name__)
SCOPES = ["https://www.googleapis.com/auth/drive"]
FOLDER_MIME = "application/vnd.google-apps.folder"


def _q(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "\\'")


class DriveClient:
    def __init__(self, service_account_info: dict | None = None, service=None):
        if service is None:
            from google.oauth2 import service_account
            from googleapiclient.discovery import build
            creds = service_account.Credentials.from_service_account_info(
                service_account_info, scopes=SCOPES)
            service = build("drive", "v3", credentials=creds, cache_discovery=False)
        self.svc = service
        self._folder_cache: dict[tuple[str, str], str] = {}

    @staticmethod
    def link(file_id: str) -> str:
        return f"https://drive.google.com/file/d/{file_id}/view"

    def _list(self, q: str, order_by: str | None = None) -> list[dict]:
        out, token = [], None
        while True:
            resp = self.svc.files().list(
                q=q, orderBy=order_by, pageToken=token, pageSize=100,
                fields="nextPageToken, files(id,name,size,createdTime,mimeType,parents)",
                supportsAllDrives=True, includeItemsFromAllDrives=True,
            ).execute()
            out += resp.get("files", [])
            token = resp.get("nextPageToken")
            if not token:
                return out

    def list_videos(self, folder_id: str) -> list[dict]:
        """Videos directly in the folder (not subfolders), oldest first."""
        return self._list(
            f"'{_q(folder_id)}' in parents and trashed=false and "
            f"(mimeType='video/mp4' or name contains '.mp4')",
            order_by="createdTime,name",
        )

    def find_caption(self, folder_id: str, video_name: str) -> tuple[str | None, str]:
        base = video_name.rsplit(".", 1)[0]
        files = self._list(f"'{_q(folder_id)}' in parents and trashed=false "
                           f"and name='{_q(base)}.txt'")
        if not files:
            return None, ""
        return files[0]["id"], self.read_text(files[0]["id"])

    def read_text(self, file_id: str) -> str:
        data = self.svc.files().get_media(fileId=file_id, supportsAllDrives=True).execute()
        return data.decode("utf-8-sig").strip()

    def download(self, file_id: str, dest: str) -> None:
        from googleapiclient.http import MediaIoBaseDownload
        req = self.svc.files().get_media(fileId=file_id, supportsAllDrives=True)
        with io.FileIO(dest, "wb") as fh:
            dl = MediaIoBaseDownload(fh, req, chunksize=32 * 1024 * 1024)
            done = False
            while not done:
                _, done = dl.next_chunk(num_retries=3)

    def ensure_subfolder(self, parent_id: str, name: str) -> str:
        key = (parent_id, name)
        if key in self._folder_cache:
            return self._folder_cache[key]
        found = self._list(f"'{_q(parent_id)}' in parents and trashed=false and "
                           f"mimeType='{FOLDER_MIME}' and name='{_q(name)}'")
        if found:
            fid = found[0]["id"]
        else:
            fid = self.svc.files().create(
                body={"name": name, "mimeType": FOLDER_MIME, "parents": [parent_id]},
                fields="id", supportsAllDrives=True).execute()["id"]
            log.info("Created Drive folder %s/%s", parent_id, name)
        self._folder_cache[key] = fid
        return fid

    def get_parents(self, file_id: str) -> list[str]:
        return self.svc.files().get(fileId=file_id, fields="parents",
                                    supportsAllDrives=True).execute().get("parents", [])

    def move(self, file_id: str, to_folder: str) -> None:
        parents = self.get_parents(file_id)
        if to_folder in parents:
            return  # idempotent
        self.svc.files().update(
            fileId=file_id, addParents=to_folder, removeParents=",".join(parents),
            fields="id,parents", supportsAllDrives=True).execute()

    def replace_content(self, file_id: str, local_path: str, mimetype: str = "video/mp4") -> None:
        """Overwrite an existing Drive file's bytes in place (used for H.264 pre-conversion)."""
        from googleapiclient.http import MediaFileUpload
        media = MediaFileUpload(local_path, mimetype=mimetype, resumable=True)
        self.svc.files().update(fileId=file_id, media_body=media, supportsAllDrives=True).execute()

    def find_file(self, name: str, folder_id: str | None = None) -> str | None:
        """Find a file by exact name (inside folder_id if given, else anywhere shared with us)."""
        q = f"name='{_q(name)}' and trashed=false"
        if folder_id:
            q = f"'{_q(folder_id)}' in parents and " + q
        files = self._list(q)
        return files[0]["id"] if files else None

    def write_text(self, file_id: str, text: str) -> None:
        """Overwrite a Drive text file's content."""
        from googleapiclient.http import MediaIoBaseUpload
        media = MediaIoBaseUpload(io.BytesIO(text.encode("utf-8")), mimetype="text/plain")
        self.svc.files().update(fileId=file_id, media_body=media, supportsAllDrives=True).execute()

    def append_lines(self, file_id: str, lines: list[str]) -> int:
        """Append lines to a Drive text file, skipping ones already in it. Returns count added."""
        from googleapiclient.http import MediaIoBaseUpload
        current = self.read_text(file_id)
        have = {ln.strip().split("?")[0].rstrip("/") for ln in current.splitlines() if ln.strip()}
        new = []
        for ln in lines:
            key = ln.strip().split("?")[0].rstrip("/")
            if key and key not in have:
                have.add(key)
                new.append(ln.strip())
        if not new:
            return 0
        text = (current + "\n" if current else "") + "\n".join(new) + "\n"
        media = MediaIoBaseUpload(io.BytesIO(text.encode("utf-8")), mimetype="text/plain")
        self.svc.files().update(fileId=file_id, media_body=media, supportsAllDrives=True).execute()
        return len(new)

    def delete(self, file_id: str) -> bool:
        """Delete a file (or trash it). Returns False if the owner's sharing forbids deleting."""
        try:
            self.svc.files().delete(fileId=file_id, supportsAllDrives=True).execute()
            return True
        except Exception as exc:  # noqa: BLE001
            log.info("Drive delete forbidden/failed (%s), trying trash...", exc)
        try:
            self.svc.files().update(
                fileId=file_id, body={"trashed": True}, supportsAllDrives=True
            ).execute()
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("Drive trash failed (%s); caller may move to subfolder instead", exc)
            return False
