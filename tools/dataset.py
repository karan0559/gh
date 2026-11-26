"""Facts about the dataset the tools serve: the Olist Brazilian E-Commerce Public Dataset.

The analysis window is the run of months with near-complete data (decision D9 in docs/DATA_DECISIONS.md). Questions
about periods outside it get "no data" rather than a rate computed from a handful of orders.
"""

from __future__ import annotations

import datetime
from typing import Literal

DATASET_NAME = "Olist Brazilian E-Commerce Public Dataset"
SOURCE_URL = "https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce"
LICENSE = "CC BY-NC-SA 4.0"
ATTRIBUTION = f"Data: {DATASET_NAME} by Olist, {LICENSE} ({SOURCE_URL})."
CURRENCY = "BRL"
DATA_START = datetime.date(2017, 1, 1)
DATA_END = datetime.date(2018, 8, 31)
HISTORICAL_WINDOW = (DATA_START, DATA_END)
DISPATCH_WINDOW = (datetime.date(2026, 9, 1), datetime.date(2026, 10, 31))
DataWindow = tuple[datetime.date, datetime.date]

State = Literal[
    "AC", "AL", "AM", "AP", "BA", "CE", "DF", "ES", "GO", "MA", "MG", "MS", "MT", "PA",
    "PB", "PE", "PI", "PR", "RJ", "RN", "RO", "RR", "RS", "SC", "SE", "SP", "TO", "DL", "KA", "MH", "TG",
]  # fmt: skip
STATE_NAMES: dict[str, str] = {
    "AC": "Acre",
    "AL": "Alagoas",
    "AM": "Amazonas",
    "AP": "Amapá",
    "BA": "Bahia",
    "CE": "Ceará",
    "DF": "Distrito Federal",
    "ES": "Espírito Santo",
    "GO": "Goiás",
    "MA": "Maranhão",
    "MG": "Minas Gerais",
    "MS": "Mato Grosso do Sul",
    "MT": "Mato Grosso",
    "PA": "Pará",
    "PB": "Paraíba",
    "PE": "Pernambuco",
    "PI": "Piauí",
    "PR": "Paraná",
    "RJ": "Rio de Janeiro",
    "RN": "Rio Grande do Norte",
    "RO": "Rondônia",
    "RR": "Roraima",
    "RS": "Rio Grande do Sul",
    "SC": "Santa Catarina",
    "SE": "Sergipe",
    "SP": "São Paulo",
    "TO": "Tocantins",
    "DL": "Delhi",
    "KA": "Karnataka",
    "MH": "Maharashtra",
    "TG": "Telangana",
}
SELLER_ID_PATTERN = r"^[0-9a-f]{32}$"
