from __future__ import annotations

import json
import logging
import re
import shutil
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup
import win32com.client

try:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
except ImportError:
    webdriver = None

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)
LOG_FILE = LOG_DIR / "actualizacion.log"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/150 Safari/537.36"
    ),
    "Accept-Language": "es-PE,es;q=0.9,en;q=0.8",
}


@dataclass
class Quote:
    ticker: str
    price: float
    previous_close: float | None
    source: str

    @property
    def daily_change(self) -> float | None:
        if not self.previous_close:
            return None
        return self.price / self.previous_close - 1


def load_config() -> dict[str, Any]:
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def fetch_yahoo(ticker: str, timeout: int) -> Quote:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
    params = {"range": "5d", "interval": "1d", "includePrePost": "false"}
    response = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    result = payload.get("chart", {}).get("result")
    if not result:
        raise RuntimeError(f"Yahoo no devolvió datos para {ticker}")
    meta = result[0].get("meta", {})
    price = meta.get("regularMarketPrice")
    previous = meta.get("chartPreviousClose") or meta.get("previousClose")
    if price is None:
        closes = result[0].get("indicators", {}).get("quote", [{}])[0].get("close", [])
        valid = [v for v in closes if isinstance(v, (int, float))]
        price = valid[-1] if valid else None
        previous = valid[-2] if len(valid) >= 2 else previous
    if price is None:
        raise RuntimeError(f"Precio no encontrado en Yahoo para {ticker}")
    return Quote(ticker, float(price), float(previous) if previous else None, "Yahoo Finance")


def parse_number(raw: str) -> float:
    cleaned = raw.replace("US$", "").replace("S/", "").replace("S/.", "")
    cleaned = cleaned.replace("$", "").replace(" ", "").replace("\xa0", "")
    # BVL usa punto decimal y coma de miles en las tablas públicas.
    cleaned = cleaned.replace(",", "")
    match = re.search(r"-?\d+(?:\.\d+)?", cleaned)
    if not match:
        raise ValueError(f"No se pudo interpretar el número: {raw!r}")
    return float(match.group(0))


def _get_text(url: str, timeout: int) -> str:
    response = requests.get(url, headers=HEADERS, timeout=timeout)
    response.raise_for_status()
    response.encoding = response.apparent_encoding or response.encoding
    return BeautifulSoup(response.text, "html.parser").get_text(" ", strip=True)


def _extract_minsur_from_html(html: str) -> float | None:
    """Extrae el último precio de MINSURI1 desde la tabla de movimientos diarios."""
    soup = BeautifulSoup(html, "html.parser")

    for row in soup.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])]
        normalized = [re.sub(r"\s+", " ", c).strip().upper() for c in cells]
        if not any(c == "MINSURI1" for c in normalized):
            continue

        table = row.find_parent("table")
        headers: list[str] = []
        if table:
            header_row = table.find("tr")
            if header_row:
                headers = [
                    re.sub(r"\s+", " ", c.get_text(" ", strip=True)).strip().lower()
                    for c in header_row.find_all(["th", "td"])
                ]

        # Prioridad: columna identificada como cierre, última cotización o precio.
        preferred = ("cierre", "última", "ultima", "último", "ultimo", "precio")
        for keyword in preferred:
            for idx, header in enumerate(headers):
                if keyword in header and idx < len(cells):
                    try:
                        value = parse_number(cells[idx])
                        if 0 < value < 1000:
                            return value
                    except ValueError:
                        pass

        # Respaldo para el formato habitual de BVL:
        # empresa, nemónico, segmento, anterior, fecha, apertura, cierre, ...
        ticker_idx = normalized.index("MINSURI1")
        after_ticker = cells[ticker_idx + 1:]
        monetary: list[float] = []
        for cell in after_ticker:
            if re.search(r"(?:S/|S/\.|PEN)", cell, flags=re.IGNORECASE):
                try:
                    value = parse_number(cell)
                    if 0 < value < 1000:
                        monetary.append(value)
                except ValueError:
                    pass
        if len(monetary) >= 3:
            return monetary[2]  # anterior, apertura, cierre
        if monetary:
            return monetary[-1]

        # Último respaldo: números pequeños después de la fecha, excluyendo porcentajes.
        joined = " | ".join(after_ticker)
        date_match = re.search(r"\b\d{2}/\d{2}/\d{2,4}\b", joined)
        tail = joined[date_match.end():] if date_match else joined
        candidates = []
        for raw in re.findall(r"(?<![\d%])\d+(?:[.,]\d+)?(?![\d%])", tail):
            try:
                value = float(raw.replace(",", "."))
                if 0 < value < 1000:
                    candidates.append(value)
            except ValueError:
                pass
        if candidates:
            return candidates[1] if len(candidates) >= 2 else candidates[0]

    return None


def fetch_bvl_minsur(timeout: int) -> Quote:
    """Lee MINSURI1 desde Movimientos diarios de la BVL.

    Primero intenta la respuesta HTML directa. Si la tabla se carga con
    JavaScript, usa Chrome en modo headless y espera a que aparezca el ticker.
    """
    url = "https://www.bvl.com.pe/mercado/movimientos-diarios"

    # Intento 1: HTML directo.
    try:
        response = requests.get(url, headers=HEADERS, timeout=timeout)
        response.raise_for_status()
        price = _extract_minsur_from_html(response.text)
        if price is not None:
            return Quote("MINSURI1", price, None, "BVL - movimientos diarios")
    except Exception as exc:
        logging.warning("Lectura directa BVL MINSURI1 falló: %s", exc)

    # Intento 2: página renderizada por Chrome.
    if webdriver is None:
        raise RuntimeError(
            "La BVL requiere página renderizada. Ejecuta instalar.bat para instalar Selenium."
        )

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
            # Guardamos una muestra del texto para facilitar diagnóstico futuro.
            body = driver.find_element(By.TAG_NAME, "body").text
            pos = body.upper().find("MINSURI1")
            sample = body[max(0, pos - 100):pos + 500] if pos >= 0 else body[:500]
            raise RuntimeError(f"MINSURI1 apareció, pero no se pudo interpretar su precio. Contexto: {sample}")
        return Quote("MINSURI1", price, None, "BVL - movimientos diarios")
    except Exception as exc:
        raise RuntimeError(f"No se pudo leer MINSURI1 desde movimientos diarios de la BVL: {exc}") from exc
    finally:
        if driver is not None:
            driver.quit()

def fetch_bvl_pml(timeout: int) -> Quote:
    """Lee PML desde el reporte oficial de negociación en bolsas extranjeras.

    Estructura publicada por BVL por fila:
    nemónico, empresa, mercado, anterior, fecha, apertura, cierre, máxima,
    mínima, volumen y variación. Se toma la columna Cierre US$.
    """
    url = "https://documents.bvl.com.pe/pubdif/boldia/AdrNyse.htm"
    response = requests.get(url, headers=HEADERS, timeout=timeout)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    for row in soup.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])]
        if not cells or cells[0].strip().upper() != "PML":
            continue
        # En el reporte actual, cierre se encuentra después de anterior, fecha y apertura.
        if len(cells) >= 7:
            price = parse_number(cells[6])
            if 0 < price < 1000:
                return Quote("PML", price, None, "BVL - valores extranjeros")

        # Respaldo por texto: ticker, empresa, mercado, anterior, fecha,
        # apertura, cierre. Se toma el cuarto número de cotización de la fila.
        row_text = " ".join(cells)
        nums = re.findall(r"(?<!\d)(\d+(?:\.\d+)?)(?!\d)", row_text)
        if len(nums) >= 5:
            price = float(nums[4])
            if 0 < price < 1000:
                return Quote("PML", price, None, "BVL - valores extranjeros")

    raise RuntimeError("No se encontró la fila PML en el reporte oficial AdrNyse.htm")


def fetch_bvl(ticker: str, timeout: int, company_code: str | None = None) -> Quote:
    del company_code  # conservado por compatibilidad con config.json
    ticker = ticker.upper()
    if ticker == "MINSURI1":
        return fetch_bvl_minsur(timeout)
    if ticker == "PML":
        return fetch_bvl_pml(timeout)
    raise RuntimeError(f"No hay una fuente BVL configurada para {ticker}")

def make_backup(excel_path: Path, folder_name: str) -> Path:
    backup_dir = excel_path.parent / folder_name
    backup_dir.mkdir(exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = backup_dir / f"{excel_path.stem}_{timestamp}{excel_path.suffix}"
    shutil.copy2(excel_path, backup_path)
    return backup_path


def ensure_sheet(workbook: Any, name: str) -> Any:
    try:
        return workbook.Worksheets(name)
    except Exception:
        sheet = workbook.Worksheets.Add(After=workbook.Worksheets(workbook.Worksheets.Count))
        sheet.Name = name
        return sheet


def append_history(workbook: Any, quotes: dict[str, Quote]) -> None:
    sheet = ensure_sheet(workbook, "Historial")
    if not sheet.Cells(3, 1).Value:
        headers = ["Fecha/Hora", "Ticker", "Precio", "Cierre anterior", "Variación diaria", "Fuente"]
        for col, header in enumerate(headers, start=1):
            sheet.Cells(3, col).Value = header
    next_row = max(sheet.Cells(sheet.Rows.Count, 1).End(-4162).Row + 1, 4)  # xlUp
    now = datetime.now()
    for quote in quotes.values():
        sheet.Cells(next_row, 1).Value = now
        sheet.Cells(next_row, 2).Value = quote.ticker
        sheet.Cells(next_row, 3).Value = quote.price
        sheet.Cells(next_row, 4).Value = quote.previous_close
        sheet.Cells(next_row, 5).Value = quote.daily_change
        sheet.Cells(next_row, 6).Value = quote.source
        next_row += 1
    sheet.Columns(1).NumberFormat = "dd/mm/yyyy hh:mm"
    sheet.Columns(3).NumberFormat = "0.0000"
    sheet.Columns(5).NumberFormat = "0.00%"


def append_log_sheet(workbook: Any, results: list[tuple[str, str, float | None, str]]) -> None:
    sheet = ensure_sheet(workbook, "Log")
    if not sheet.Cells(3, 1).Value:
        headers = ["Fecha/Hora", "Ticker", "Resultado", "Precio", "Detalle"]
        for col, header in enumerate(headers, start=1):
            sheet.Cells(3, col).Value = header
    next_row = max(sheet.Cells(sheet.Rows.Count, 1).End(-4162).Row + 1, 4)
    now = datetime.now()
    for ticker, status, price, detail in results:
        sheet.Cells(next_row, 1).Value = now
        sheet.Cells(next_row, 2).Value = ticker
        sheet.Cells(next_row, 3).Value = status
        sheet.Cells(next_row, 4).Value = price
        sheet.Cells(next_row, 5).Value = detail
        next_row += 1
    sheet.Columns(1).NumberFormat = "dd/mm/yyyy hh:mm:ss"


def update_excel(excel_path: Path, config: dict[str, Any], quotes: dict[str, Quote], errors: dict[str, str]) -> None:
    excel = win32com.client.DispatchEx("Excel.Application")
    excel.Visible = False
    excel.DisplayAlerts = False
    excel.AskToUpdateLinks = False
    workbook = None
    try:
        workbook = excel.Workbooks.Open(str(excel_path), UpdateLinks=0, ReadOnly=False)
        sheet = workbook.Worksheets(config["sheet_prices"])
        results: list[tuple[str, str, float | None, str]] = []
        for asset in config["assets"]:
            ticker = asset["ticker"]
            if ticker in quotes:
                quote = quotes[ticker]
                sheet.Range(asset["cell"]).Value = quote.price
                results.append((ticker, "OK", quote.price, quote.source))
            else:
                results.append((ticker, "ERROR", None, errors.get(ticker, "Error desconocido")))
        append_history(workbook, quotes)
        append_log_sheet(workbook, results)
        workbook.RefreshAll()
        excel.CalculateFull()
        workbook.Save()
    finally:
        if workbook is not None:
            workbook.Close(SaveChanges=True)
        excel.Quit()


def main() -> int:
    started = time.time()
    config = load_config()
    excel_path = Path(config["excel_path"])
    if not excel_path.exists():
        logging.error("No existe el archivo configurado: %s", excel_path)
        logging.error("Edita config.json y coloca el nombre/ruta exactos de tu Excel.")
        return 2

    try:
        backup = make_backup(excel_path, config.get("backup_folder", "Backups_Portafolio"))
        logging.info("Backup creado: %s", backup)
    except Exception as exc:
        logging.exception("No se pudo crear el backup: %s", exc)
        return 3

    quotes: dict[str, Quote] = {}
    errors: dict[str, str] = {}
    timeout = int(config.get("timeout_seconds", 20))

    for asset in config["assets"]:
        ticker = asset["ticker"]
        try:
            if asset["source"] == "yahoo":
                quote = fetch_yahoo(ticker, timeout)
            elif asset["source"] == "bvl":
                quote = fetch_bvl(ticker, timeout, asset.get("company_code"))
            else:
                raise ValueError(f"Fuente no soportada: {asset['source']}")
            quotes[ticker] = quote
            logging.info("%-10s OK   %.4f (%s)", ticker, quote.price, quote.source)
        except Exception as exc:
            errors[ticker] = str(exc)
            logging.error("%-10s ERROR %s", ticker, exc)

    if not quotes:
        logging.error("No se obtuvo ninguna cotización. El Excel no será modificado.")
        return 4

    try:
        update_excel(excel_path, config, quotes, errors)
    except Exception as exc:
        logging.exception("No se pudo actualizar Excel: %s", exc)
        return 5

    elapsed = time.time() - started
    logging.info("Proceso finalizado: %d OK, %d errores, %.1f segundos", len(quotes), len(errors), elapsed)
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
