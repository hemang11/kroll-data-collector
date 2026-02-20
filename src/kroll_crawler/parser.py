from __future__ import annotations

from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup


class DocketItem:
    def __init__(
        self,
        docket_no: str,
        title: str,
        date_filed: str,
        download_url: str,
        attachments: List[Dict[str, str]],
    ) -> None:
        self.docket_no = docket_no
        self.title = title
        self.date_filed = date_filed
        self.download_url = download_url
        self.attachments = attachments


def extract_text_from_html(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    if "<" not in value:
        return value.strip()
    soup = BeautifulSoup(value, "html.parser")
    return soup.get_text(" ", strip=True)


def extract_links_from_value(value: Any, base_url: str) -> List[Dict[str, str]]:
    links: List[Dict[str, str]] = []
    if not isinstance(value, str):
        return links
    if "<a" not in value.lower():
        return links
    soup = BeautifulSoup(value, "html.parser")
    for a in soup.find_all("a", href=True):
        links.append(
            {"text": a.get_text(strip=True), "href": urljoin(base_url, a["href"])}
        )
    return links


def extract_download_url_from_description(value: Any, base_url: str) -> str:
    if not isinstance(value, str):
        return ""
    soup = BeautifulSoup(value, "html.parser")
    a = soup.find("a", href=True)
    if a and a.get("href"):
        href = urljoin(base_url, a["href"])
        if "Home-DownloadPDF" in href or ".pdf" in href.lower():
            return href
    return ""


def extract_pdf_url_from_values(values: List[Any], base_url: str) -> Optional[str]:
    for v in values:
        if not isinstance(v, str):
            continue
        if "DownloadPDF" in v or ".pdf" in v.lower():
            soup = BeautifulSoup(v, "html.parser")
            a = soup.find("a", href=True)
            if a:
                return urljoin(base_url, a["href"])
            if v.startswith("http"):
                return v
    return None


def extract_attachments_from_text_and_links(
    row_text: str, links: List[Dict[str, str]], main_download_url: str
) -> List[Dict[str, str]]:
    attachments: List[Dict[str, str]] = []
    has_related = "related:" in row_text.lower()

    for link in links:
        href = link.get("href", "")
        text = link.get("text", "")
        if not href or href == main_download_url:
            continue
        if "Home-DocketInfo" in href:
            continue
        if has_related and text.isdigit():
            attachments.append(
                {
                    "type": "related",
                    "label": "Related",
                    "docket_number": text,
                    "download_url": href,
                }
            )
            continue
        if "attachment" in row_text.lower():
            attachments.append(
                {
                    "type": "attachment",
                    "label": "Attachment",
                    "text": text,
                    "download_url": href,
                }
            )

    return attachments


def parse_api_rows(
    data: Dict[str, Any],
    base_url: str,
    logger=None,
) -> List[DocketItem]:
    items: List[DocketItem] = []
    rows = data.get("rows") or data.get("Rows") or []
    if not isinstance(rows, list):
        return items

    for row in rows:
        if not isinstance(row, dict):
            continue

        values = list(row.values())
        try:
            row_text = " ".join([str(v) for v in values if v is not None])
        except Exception as e:
            if logger:
                logger.debug("row_text_failed error=%s row_type=%s row=%s", e, type(row), row)
            continue

        docket_raw = (
            row.get("DocketNumber")
            or row.get("docketNumber")
            or row.get("DocketNo")
            or row.get("docket_no")
            or ""
        )
        desc_raw = (
            row.get("Description")
            or row.get("DocketText")
            or row.get("docketText")
            or row.get("Title")
            or ""
        )
        date_raw = (
            row.get("DateFiled")
            or row.get("FiledDate")
            or row.get("date_filed")
            or ""
        )

        docket_no = extract_text_from_html(docket_raw)
        title = extract_text_from_html(desc_raw)
        date_filed = extract_text_from_html(date_raw)

        try:
            download_url = (
                row.get("DownloadURL")
                or row.get("DocumentLink")
                or row.get("PDFLink")
                or row.get("PdfLink")
                or row.get("PDF")
                or ""
            )
        except Exception as e:
            if logger:
                logger.debug("row_download_url_failed error=%s row=%s", e, row)
            download_url = ""
        if download_url and isinstance(download_url, str):
            if download_url.startswith("<"):
                download_url = extract_pdf_url_from_values([download_url], base_url) or ""
            elif not download_url.startswith("http"):
                download_url = urljoin(base_url, download_url)
        if not download_url:
            try:
                download_url = extract_download_url_from_description(desc_raw, base_url)
            except Exception as e:
                if logger:
                    logger.debug(
                        "extract_download_url_failed error=%s desc_type=%s desc=%s",
                        e,
                        type(desc_raw),
                        desc_raw,
                    )
                download_url = ""
        if not download_url:
            download_url = extract_pdf_url_from_values(values, base_url) or ""

        links: List[Dict[str, str]] = []
        for v in values:
            links.extend(extract_links_from_value(v, base_url))

        attachments = extract_attachments_from_text_and_links(
            row_text, links, download_url
        )

        if not docket_no and not title:
            continue
        if not download_url:
            continue

        items.append(
            DocketItem(
                docket_no=str(docket_no),
                title=str(title),
                date_filed=str(date_filed),
                download_url=download_url,
                attachments=attachments,
            )
        )

    return items
