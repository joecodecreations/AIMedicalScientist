"""Wikipedia REST & Wikimedia Commons async client for topic summaries and licensed images."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from aims.models import ReportImage
from aims.sources.base import AsyncRateLimiter, HTTPClient, SourceError, truncate_text

WIKI_REST_BASE = "https://en.wikipedia.org/api/rest_v1"
WIKI_API_URL = "https://en.wikipedia.org/w/api.php"
COMMONS_API_URL = "https://commons.wikimedia.org/w/api.php"

MAX_IMAGE_BYTES = 6 * 1024 * 1024  # 6 MB

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SLUG_RE = re.compile(r"[^a-z0-9]+")

_BLOCKED_NAME_SUBSTRINGS: tuple[str, ...] = (
    "icon",
    "logo",
    "flag",
    "symbol",
    "commons-",
    "wiki",
    "edit-",
    "question_book",
    "ambox",
    "padlock",
    "disambig",
    "stub",
    "oojs",
)

_ALLOWED_RASTER_MIMES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif"})
_SVG_MIME = "image/svg+xml"

_MIME_TO_EXT: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/svg+xml": "svg",
}

_FREE_CC_RE = re.compile(r"^cc[\s\-]+by([\s\-]+sa)?(\b|$)", re.IGNORECASE)
_GERMAN_CHARS_RE = re.compile(r"[äöüßÄÖÜ]")
_GERMAN_WORDS: tuple[str, ...] = (
    " der ",
    " die ",
    " das ",
    " und ",
    " während ",
    " mit ",
    " für ",
    " von ",
    " bei ",
    " ein ",
    " eine ",
    " einer ",
    " einem ",
)


def _looks_non_english(text: str) -> bool:
    """Return True if a caption appears to be German/non-English."""
    if not text:
        return False
    if _GERMAN_CHARS_RE.search(text):
        return True
    padded = f" {text.lower()} "
    return any(word in padded for word in _GERMAN_WORDS)


def _strip_html(raw: Any) -> str:
    """Remove HTML tags, unescape entities, and normalize whitespace."""
    if not raw:
        return ""
    text = _HTML_TAG_RE.sub(" ", str(raw))
    text = html.unescape(text)
    return " ".join(text.split())


def _normalize_url(url: str | None) -> str:
    """Prefix protocol-relative URLs with https:."""
    if not url:
        return ""
    clean = url.strip()
    if clean.startswith("//"):
        return f"https:{clean}"
    return clean


def _is_blocked_filename(file_title: str) -> bool:
    """Return True if a Wikimedia file title looks like an icon, logo, or maintenance asset."""
    lower = file_title.lower()
    return any(substr in lower for substr in _BLOCKED_NAME_SUBSTRINGS)


def _is_free_license(license_short: str) -> bool:
    """Return True only for clearly free/open licenses (CC BY, CC BY-SA, CC0, PD, No restrictions)."""
    clean = " ".join(license_short.strip().split())
    if not clean:
        return False
    lower = clean.lower()
    # Explicitly reject non-commercial or no-derivatives variants.
    if "by-nc" in lower or "by-nd" in lower or "nc-" in lower or "-nc" in lower or "-nd" in lower:
        return False
    if lower in {"cc0", "cc-zero", "public domain", "pd", "no restrictions"}:
        return True
    if lower.startswith("cc0 ") or lower.startswith("cc0-"):
        return True
    if lower.startswith("public domain"):
        return True
    if lower.startswith("pd-") or lower.startswith("pd "):
        return True
    if "no restrictions" in lower:
        return True
    return bool(_FREE_CC_RE.match(clean))


def _slugify_filename(file_title: str, existing: set[str]) -> str:
    """Create a unique URL-safe slug (max 60 chars) from a Wikimedia File: title."""
    name = file_title
    if name.lower().startswith("file:"):
        name = name[5:]
    # Strip trailing file extension.
    stem = Path(name).stem or name
    slug = _SLUG_RE.sub("-", stem.lower()).strip("-")
    if not slug:
        slug = "image"
    slug = slug[:60].rstrip("-") or "image"
    if slug not in existing:
        existing.add(slug)
        return slug
    counter = 2
    while True:
        suffix = f"-{counter}"
        candidate = f"{slug[: 60 - len(suffix)].rstrip('-')}{suffix}"
        if candidate not in existing:
            existing.add(candidate)
            return candidate
        counter += 1


def _display_title_from_file(file_title: str) -> str:
    name = file_title[5:] if file_title.lower().startswith("file:") else file_title
    stem = Path(name).stem or name
    return " ".join(stem.replace("_", " ").split())


@dataclass(slots=True)
class WikiSummary:
    """Summary metadata retrieved from English Wikipedia."""

    title: str
    extract: str
    page_url: str
    lead_image_url: str | None = None


class WikipediaClient:
    """Async client for English Wikipedia REST API and Wikimedia Commons image metadata."""

    def __init__(
        self,
        http: HTTPClient,
        *,
        rate_limiter: AsyncRateLimiter | None = None,
    ) -> None:
        self.http = http
        self.rate_limiter = rate_limiter or AsyncRateLimiter(5.0)

    async def _search_top_title(self, topic: str) -> str | None:
        """Fall back to MediaWiki search API to resolve the best matching Wikipedia page title."""
        params = {
            "action": "query",
            "list": "search",
            "srsearch": topic.strip(),
            "srlimit": "1",
            "format": "json",
        }
        data = await self.http.get_json(
            WIKI_API_URL,
            params=params,
            rate_limiter=self.rate_limiter,
            allow_404=True,
        )
        if not isinstance(data, dict):
            return None
        hits = (data.get("query") or {}).get("search") or []
        if not hits or not isinstance(hits[0], dict):
            return None
        title = str(hits[0].get("title") or "").strip()
        return title or None

    @staticmethod
    def _encode_title(title: str) -> str:
        return quote(title.strip().replace(" ", "_"), safe="")

    async def fetch_summary(self, topic: str) -> WikiSummary | None:
        """Fetch a Wikipedia page summary, falling back to search on 404."""
        clean = topic.strip()
        if not clean:
            return None
        try:
            url = f"{WIKI_REST_BASE}/page/summary/{self._encode_title(clean)}"
            data = await self.http.get_json(
                url,
                rate_limiter=self.rate_limiter,
                allow_404=True,
            )
            if not isinstance(data, dict):
                hit_title = await self._search_top_title(clean)
                if not hit_title:
                    return None
                url = f"{WIKI_REST_BASE}/page/summary/{self._encode_title(hit_title)}"
                data = await self.http.get_json(
                    url,
                    rate_limiter=self.rate_limiter,
                    allow_404=True,
                )
            if not isinstance(data, dict):
                return None

            title = str(data.get("title") or clean).strip()
            extract = str(data.get("extract") or "").strip()
            if not extract:
                return None
            content_urls = data.get("content_urls") or {}
            desktop = content_urls.get("desktop") or {}
            page_url = str(
                desktop.get("page") or f"https://en.wikipedia.org/wiki/{self._encode_title(title)}"
            ).strip()
            orig = data.get("originalimage") or {}
            thumb = data.get("thumbnail") or {}
            lead_raw = orig.get("source") or thumb.get("source")
            lead_image_url = _normalize_url(str(lead_raw)) if lead_raw else None
            return WikiSummary(
                title=title,
                extract=extract,
                page_url=page_url,
                lead_image_url=lead_image_url or None,
            )
        except (SourceError, KeyError, TypeError, ValueError):
            return None

    async def fetch_images(self, topic: str, *, limit: int = 8) -> list[ReportImage]:
        """Fetch freely licensed, high-resolution images for a Wikipedia topic."""
        clean = topic.strip()
        if not clean or limit <= 0:
            return []
        try:
            media_url = f"{WIKI_REST_BASE}/page/media-list/{self._encode_title(clean)}"
            media_data = await self.http.get_json(
                media_url,
                rate_limiter=self.rate_limiter,
                allow_404=True,
            )
            if not isinstance(media_data, dict):
                hit_title = await self._search_top_title(clean)
                if not hit_title:
                    return []
                media_url = f"{WIKI_REST_BASE}/page/media-list/{self._encode_title(hit_title)}"
                media_data = await self.http.get_json(
                    media_url,
                    rate_limiter=self.rate_limiter,
                    allow_404=True,
                )
            if not isinstance(media_data, dict):
                return []

            raw_items = media_data.get("items") or []
            candidates: list[dict[str, Any]] = []
            seen_titles: set[str] = set()
            for item in raw_items:
                if not isinstance(item, dict) or item.get("type") != "image":
                    continue
                file_title = str(item.get("title") or "").strip()
                if not file_title or _is_blocked_filename(file_title):
                    continue
                if not file_title.lower().startswith("file:"):
                    file_title = f"File:{file_title}"
                norm_key = file_title.replace("_", " ").lower()
                if norm_key in seen_titles:
                    continue
                seen_titles.add(norm_key)

                caption_obj = item.get("caption")
                caption_text = (
                    _strip_html(caption_obj.get("text"))
                    if isinstance(caption_obj, dict)
                    else _strip_html(caption_obj)
                )
                srcset = item.get("srcset") or []
                fallback_src = ""
                if isinstance(srcset, list) and srcset:
                    last_entry = srcset[-1]
                    if isinstance(last_entry, dict) and last_entry.get("src"):
                        fallback_src = _normalize_url(str(last_entry["src"]))

                candidates.append(
                    {
                        "title": file_title,
                        "norm_key": norm_key,
                        "caption": caption_text,
                        "fallback_src": fallback_src,
                        "lead": bool(item.get("leadImage")),
                    }
                )
                if len(candidates) >= 50:
                    break

            if not candidates:
                return []

            commons_params = {
                "action": "query",
                "titles": "|".join(c["title"] for c in candidates),
                "prop": "imageinfo",
                "iiprop": "url|mime|size|extmetadata",
                "iiextmetadatalanguage": "en",
                "iiurlwidth": "1200",
                "format": "json",
            }
            commons_data = await self.http.get_json(
                COMMONS_API_URL,
                params=commons_params,
                rate_limiter=self.rate_limiter,
                allow_404=True,
            )
            if not isinstance(commons_data, dict):
                return []

            pages = (commons_data.get("query") or {}).get("pages") or {}
            info_by_key: dict[str, dict[str, Any]] = {}
            if isinstance(pages, dict):
                for page in pages.values():
                    if not isinstance(page, dict):
                        continue
                    page_title = str(page.get("title") or "").strip()
                    imageinfo = page.get("imageinfo") or []
                    if not page_title or not imageinfo or not isinstance(imageinfo[0], dict):
                        continue
                    info_by_key[page_title.replace("_", " ").lower()] = imageinfo[0]

            images: list[ReportImage] = []
            used_slugs: set[str] = set()
            hero_assigned = False

            for cand in candidates:
                if len(images) >= limit:
                    break
                info = info_by_key.get(cand["norm_key"])
                if not info:
                    continue

                mime = str(info.get("mime") or "").strip().lower()
                try:
                    width = int(info.get("width") or 0)
                    height = int(info.get("height") or 0)
                except (TypeError, ValueError):
                    continue

                if mime == _SVG_MIME:
                    if width < 600:
                        continue
                    thumburl = _normalize_url(str(info.get("thumburl") or ""))
                    if not thumburl:
                        continue
                    effective_mime = "image/png"
                    effective_width = int(info.get("thumbwidth") or width)
                    effective_height = int(info.get("thumbheight") or height)
                elif mime in _ALLOWED_RASTER_MIMES:
                    if width < 400:
                        continue
                    thumburl = _normalize_url(
                        str(info.get("thumburl") or info.get("url") or cand["fallback_src"])
                    )
                    if not thumburl:
                        continue
                    effective_mime = mime
                    effective_width = int(info.get("thumbwidth") or width)
                    effective_height = int(info.get("thumbheight") or height)
                else:
                    continue

                extmeta = info.get("extmetadata") or {}
                if not isinstance(extmeta, dict):
                    extmeta = {}
                license_short = _strip_html((extmeta.get("LicenseShortName") or {}).get("value"))
                if not _is_free_license(license_short):
                    continue

                license_url = _strip_html((extmeta.get("LicenseUrl") or {}).get("value")) or None
                artist = truncate_text(
                    _strip_html((extmeta.get("Artist") or {}).get("value")),
                    max_chars=200,
                )
                display_title = _display_title_from_file(cand["title"])
                image_desc = _strip_html((extmeta.get("ImageDescription") or {}).get("value"))
                raw_caption = cand["caption"] or image_desc
                if _looks_non_english(raw_caption):
                    raw_caption = display_title
                caption = truncate_text(raw_caption, max_chars=240)

                source_url = _normalize_url(
                    str(
                        info.get("descriptionurl")
                        or f"https://commons.wikimedia.org/wiki/{quote(cand['title'].replace(' ', '_'), safe=':')}"
                    )
                )

                role: str = "gallery"
                if cand["lead"] and not hero_assigned:
                    role = "hero"
                    hero_assigned = True

                images.append(
                    ReportImage(
                        id=_slugify_filename(cand["title"], used_slugs),
                        kind="wikimedia",
                        title=display_title,
                        caption=caption,
                        credit=artist,
                        license=license_short,
                        license_url=license_url,
                        source_url=source_url,
                        remote_url=thumburl,
                        mime=effective_mime,
                        width=effective_width or None,
                        height=effective_height or None,
                        role="hero" if role == "hero" else "gallery",
                    )
                )

            return images
        except (SourceError, KeyError, TypeError, ValueError):
            return []

    async def download_image(self, image: ReportImage, dest_dir: Path) -> ReportImage:
        """Download image.remote_url to dest_dir (max 6 MB, image/* only). Returns updated copy."""
        if not image.remote_url:
            return image
        try:
            result = await self.http.get_bytes(
                image.remote_url,
                rate_limiter=self.rate_limiter,
                max_bytes=MAX_IMAGE_BYTES,
                allow_404=True,
            )
            if result is None:
                return image
            data, content_type = result
            if not data or len(data) > MAX_IMAGE_BYTES:
                return image
            if not content_type.startswith("image/"):
                return image
            ext = _MIME_TO_EXT.get(content_type) or _MIME_TO_EXT.get(image.mime, "jpg")
            filename = f"{image.id}.{ext}"
            dest_dir.mkdir(parents=True, exist_ok=True)
            (dest_dir / filename).write_bytes(data)
            return image.model_copy(update={"filename": filename, "mime": content_type})
        except (SourceError, OSError, ValueError):
            return image
