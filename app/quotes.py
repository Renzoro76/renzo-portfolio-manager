from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

import requests
from bs4 import BeautifulSoup

try:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
except ImportError:
    webdriver = None

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150 Safari/537.36"
    ),
    "Accept-Language": "es-PE,es;q=0.9,en;q=0.8",
}


@dataclass
class Quote:
    ticker: str
    price: float
    previous_close: Optional[float]
    source: str

    @property
    def daily_change(self) -> Optional[float]:
        if self.previous_close in (None, 0):
            return None
        return self.price / self.previous_close - 1


def fetch_yahoo(ticker: str, timeout: int = 20) -> Quote:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
    params = {"range": "5d", "interval": "1d", "includePrePost": "false"}
    response = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    result = payload.get("chart", {}).get("result")
    if not result:
        raise RuntimeError(f"Yahoo no devolvió datos para {ticker}")
    result0 = result[0]
    meta = result0.get("meta", {})
    price = meta.get("regularMarketPrice")
    previous = meta.get("chartPreviousClose") or meta.get("previousClose")
    if price is None:
        closes = result0.get("indicators", {}).get("quote", [{}])[0].get("close", [])
        valid = [v for v in closes if isinstance(v, (int, float))]
        price = valid[-1] if valid else None
        previous = valid[-2] if len(valid) >= 2 else previous
    if price is None:
        raise RuntimeError(f"Precio no encontrado en Yahoo para {ticker}")
    return Quote(ticker, float(price), float(previous) if previous else None, "Yahoo Finance")


def _parse_number(raw: str) -> float:
    cleaned = raw.replace("US$", "").replace("S/", "").replace("S/.", "")
    cleaned = cleaned.replace("$", "").replace(" ", "").replace("\xa0", "")
    cleaned = cleaned.replace(",", "")
    match = re.search(r"-?\d+(?:\.\d+)?", cleaned)
    if not match:
        raise ValueError(f"No se pudo interpretar el número: {raw!r}")
    return float(match.group(0))


def _extract_minsur_from_html(html: str) -> Optional[float]:
    soup = BeautifulSoup(html, "html.parser")
    for row in soup.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])]
        normalized = [re.sub(r"\s+", " ", c).strip().upper() for c in cells]
        if "MINSURI1" not in normalized:
            continue
        table = row.find_parent("table")
        headers = []
        if table:
            header_row = table.find("tr")
            if header_row:
                headers = [re.sub(r"\s+", " ", c.get_text(" ", strip=True)).strip().lower()
                           for c in header_row.find_all(["th", "td"])]
        for keyword in ("cierre", "última", "ultima", "último", "ultimo", "precio"):
            for idx, header in enumerate(headers):
                if keyword in header and idx < len(cells):
                    try:
                        value = _parse_number(cells[idx])
                        if 0 < value < 1000:
                            return value
                    except ValueError:
                        pass
        ticker_idx = normalized.index("MINSURI1")
        after = cells[ticker_idx + 1:]
        monetary = []
        for cell in after:
            if re.search(r"(?:S/|S/\.|PEN)", cell, flags=re.IGNORECASE):
                try:
                    value = _parse_number(cell)
                    if 0 < value < 1000:
                        monetary.append(value)
                except ValueError:
                    pass
        if len(monetary) >= 3:
            return monetary[2]
        if monetary:
            return monetary[-1]
    return None


def fetch_minsur(timeout: int = 20) -> Quote:
    url = "https://www.bvl.com.pe/mercado/movimientos-diarios"
    try:
        response = requests.get(url, headers=HEADERS, timeout=timeout)
        response.raise_for_status()
        price = _extract_minsur_from_html(response.text)
        if price is not None:
            return Quote("MINSURI1", price, None, "BVL - movimientos diarios")
    except Exception:
        pass

    if webdriver is None:
        raise RuntimeError("MINSURI1 requiere Selenium/Chrome. Ejecuta instalar.bat.")
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1920,1080")
    options.add_argument(f"--user-agent={HEADERS['User-Agent']}")
    driver = None
    try:
        driver = webdriver.Chrome(options=options)
        driver.set_page_load_timeout(max(timeout, 30))
        driver.get(url)
        WebDriverWait(driver, max(timeout, 30)).until(
            lambda d: "MINSURI1" in d.find_element(By.TAG_NAME, "body").text.upper()
        )
        price = _extract_minsur_from_html(driver.page_source)
        if price is None:
            raise RuntimeError("MINSURI1 apareció, pero no se pudo interpretar el precio")
        return Quote("MINSURI1", price, None, "BVL - movimientos diarios")
    finally:
        if driver is not None:
            driver.quit()


def fetch_pml(timeout: int = 20) -> Quote:
    url = "https://documents.bvl.com.pe/pubdif/boldia/AdrNyse.htm"
    response = requests.get(url, headers=HEADERS, timeout=timeout)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    for row in soup.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])]
        if cells and cells[0].strip().upper() == "PML" and len(cells) >= 7:
            price = _parse_number(cells[6])
            if 0 < price < 1000:
                return Quote("PML", price, None, "BVL - valores extranjeros")
    raise RuntimeError("No se encontró la fila PML en el reporte oficial de la BVL")


def fetch_quote(ticker: str, source: str, timeout: int = 20) -> Quote:
    ticker = ticker.upper()
    source = source.lower()
    if source == "yahoo":
        return fetch_yahoo(ticker, timeout)
    if ticker == "MINSURI1":
        return fetch_minsur(timeout)
    if ticker == "PML":
        return fetch_pml(timeout)
    raise RuntimeError(f"Fuente no soportada para {ticker}")
