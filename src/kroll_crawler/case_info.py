from __future__ import annotations

from typing import Any, Dict, List
from urllib.parse import urljoin

from bs4 import BeautifulSoup


def _extract_links(container, base_url: str) -> List[Dict[str, str]]:
    links: List[Dict[str, str]] = []
    for a in container.find_all("a", href=True):
        links.append({"text": a.get_text(" ", strip=True), "href": urljoin(base_url, a["href"])})
    return links


def _section_text(container) -> str:
    return container.get_text(" ", strip=True)


def _normalize_heading(text: str) -> str:
    return " ".join(text.split()).strip().lower()


def parse_case_info(html: str, base_url: str) -> Dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")

    result: Dict[str, Any] = {}

    headline = soup.select_one(".h-block-media__headline")
    case_no = soup.select_one(".h-block-media__excerpt")
    if headline:
        result["case_name"] = headline.get_text(" ", strip=True)
    if case_no:
        result["case_number"] = case_no.get_text(" ", strip=True)

    # Major headlines from in-page navigation
    headlines = []
    for a in soup.select("nav.nav-body a"):
        text = a.get_text(" ", strip=True)
        if text:
            headlines.append(text)
    if headlines:
        result["major_headlines"] = headlines

    # Case Background
    background = soup.select_one("#background")
    if background:
        result["case_background"] = {
            "text": _section_text(background),
            "links": _extract_links(background, base_url),
        }

    # Taxation Information
    taxation = soup.select_one("#TaxationInformation_NonCollapsible")
    if taxation:
        result["taxation_information"] = {
            "text": _section_text(taxation),
            "links": _extract_links(taxation, base_url),
        }

    # Important Information & Dates and subsections
    info_dates = soup.select_one("#information-dates")
    if info_dates:
        sections: List[Dict[str, Any]] = []
        current = None
        for node in info_dates.children:
            if getattr(node, "name", None) == "h3":
                if current:
                    sections.append(current)
                current = {
                    "title": node.get_text(" ", strip=True),
                    "text": "",
                    "links": [],
                    "list_items": [],
                }
            elif current is not None:
                # collect text, links, list items
                if getattr(node, "name", None) == "ul":
                    for li in node.find_all("li"):
                        current["list_items"].append(li.get_text(" ", strip=True))
                        current["links"].extend(_extract_links(li, base_url))
                elif getattr(node, "name", None):
                    current["text"] += (" " + node.get_text(" ", strip=True)).strip()
                    current["links"].extend(_extract_links(node, base_url))
        if current:
            sections.append(current)

        result["important_information_dates"] = {
            "text": _section_text(info_dates),
            "sections": sections,
        }

    return result
