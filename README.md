# BrtPZ

[![Python 3.8+](https://img.shields.io/badge/python-3.8+-blue.svg)](https://www.python.org/)
[![Version](https://img.shields.io/badge/version-0.1.0-green.svg)](pyproject.toml)
[![Type Checked](https://img.shields.io/badge/types-py.typed-informational.svg)](brt_pz/py.typed)
[![BRT REST API](https://img.shields.io/badge/BRT_API-REST_v1_Shipments-orange.svg)](https://api.brt.it/)

**BrtPZ** is a Python client library for the official **BRT (Bartolini) REST API Shipment service (v1)**. Designed according to the technical specifications of BRT SpA, it provides typed schemas and robust HTTP operations for shipment creation and cancellation.

---

## Features

- **Official BRT Shipment & Tracking API Integration**:
  - `create_shipment`: Disk B shipment generation (`POST /rest/v1/shipments/shipment`), routing calculation, and optional parcel label printing (PDF/ZPL Base64).
  - `delete_shipment`: Shipment cancellation (`PUT /rest/v1/shipments/delete`) before management by the BRT departure depot.
  - `get_tracking_by_parcel_id`: Parcel status tracking (`GET /rest/v1/tracking/parcelID/{parcelID}`) by parcel barcode ID (segnacollo).
  - `get_tracking_link`: Direct end-user tracking links for the BRT VAS web portal using the unique 12-digit shipment number returned by `create_shipment`.
  - `get_label_bytes`, `get_label_text`, & `save_label`: Label decoding and file export utilities for PDF, ZPL, and 2D digital QR codes.
- **Dedicated JSON Schemas & Typings**: Full PEP 589 `TypedDict` definitions in [`brt_pz/schemas.py`](brt_pz/schemas.py) matching BRT specifications (`CreateData`, `LabelParameters`, `ActualSender`, `ReturnShipmentConsignee`, `Parcel`, `AdrData`, `DeleteData`, `CreateResult`, `DeleteResult`, `ParcelIDResult`, `TtParcelIdResponse`, `Spedizione`, `ExecutionMessage`, etc.).
- **Automatic Account Injection**: Injects the BRT API `account` object (`userID`, `password`) into request bodies automatically.
- **Default Depot & Customer Code Inheritance**: Configurable default `departureDepot` and `senderCustomerCode` auto-injected if omitted.
- **Connection Pooling & Resiliency**: Built on `requests.Session` with HTTP Keep-Alive and exponential backoff retries on transient errors (`429`, `500`, `502`, `503`, `504`).
- **Strict Typing & IDE Autocomplete**: PEP 561 compliance (`py.typed`) and `.pyi` stubs.

---

## Installation

```bash
git clone https://github.com/Nicolas-Personal-Zucchero/BrtPZ.git
cd BrtPZ
pip install -e .
```

---

## Quick Start

### 1. Initialize Client

```python
from brt_pz import BrtPZ, CreateData

client = BrtPZ(
    user_id="your_user_id",
    password="your_password",
    customer_code=1020100,      # Default senderCustomerCode
    departure_depot=102,        # Default departureDepot
)
```

### 2. Create a Shipment

```python
shipment_data: CreateData = {
    "deliveryFreightTypeCode": "DAP",
    "consigneeCompanyName": "Mario Rossi",
    "consigneeAddress": "Via dell'Indipendenza 1",
    "consigneeZIPCode": "40121",
    "consigneeCity": "Bologna",
    "consigneeProvinceAbbreviation": "BO",
    "consigneeCountryAbbreviationISOAlpha2": "IT",
    "consigneeContactName": "Mario Rossi",
    "consigneeTelephone": "051123456",
    "consigneeEMail": "mario.rossi@example.com",
    "isAlertRequired": "0",
    "isCODMandatory": "0",
    "numberOfParcels": 1,
    "weightKG": 2.5,
    "numericSenderReference": 99001,
    "alphanumericSenderReference": "ORDER-2026-01",
}

# Create shipment and generate a PDF label
result = client.create_shipment(
    shipment_data,
    is_label_required="1",
    label_parameters={"outputType": "PDF"},
)

if result:
    exec_msg = result["createResponse"]["executionMessage"]
    print(f"Status Code: {exec_msg['code']} ({exec_msg['codeDesc']})")
```

### 3. Delete a Shipment

> [!NOTE]
> According to BRT documentation, cancellation must be requested at least 5 minutes after receiving the positive response from `create_shipment`, and before the shipment is processed by the BRT depot.

```python
delete_result = client.delete_shipment(
    numeric_sender_reference=99001,
    alphanumeric_sender_reference="ORDER-2026-01",
)

if delete_result:
    exec_msg = delete_result["deleteResponse"]["executionMessage"]
    print(f"Delete Code: {exec_msg['code']} ({exec_msg['codeDesc']})")
```

### 4. Track a Parcel

```python
# Track parcel using the parcel ID (segnacollo)
track_result = client.get_tracking_by_parcel_id("065102021014099")

if track_result:
    tt_resp = track_result["ttParcelIdResponse"]
    bolla = tt_resp["bolla"]
    print(f"Shipment ID: {bolla['dati_spedizione']['spedizione_id']}")
    print(f"Status: {bolla['dati_spedizione']['descrizione_stato_sped_parte1']}")
```

### 5. Generate a Direct Tracking Link

`get_tracking_link` builds a link to the public BRT VAS portal using the unique 12-digit shipment number (`nspediz`) assigned by BRT. BRT composes that number from three `createResponse` fields returned by `create_shipment`:

| Field | Part | Digits |
| :--- | :--- | :--- |
| `departureDepot` | Departure branch code | 3 |
| `seriesNumber` | Client series number | 2 |
| `parcelNumberFrom` | Progressive parcel number | 7 |

```python
result = client.create_shipment(shipment_data, is_label_required="1")

if result:
    response = result["createResponse"]

    # Store these fields with the rest of the shipment data, then build the link
    url = client.get_tracking_link(
        parcel_number_from=response["parcelNumberFrom"],
        series_number=response["seriesNumber"],
        departure_depot=response["departureDepot"],
    )
    # departureDepot=131, seriesNumber=34, parcelNumberFrom="7180006"
    # -> https://vas.brt.it/vas/sped_det_show.hsm?nspediz=131347180006
```

Optional parameters:

```python
url = client.get_tracking_link(
    parcel_number_from=response["parcelNumberFrom"],
    series_number=response["seriesNumber"],
    departure_depot=response["departureDepot"],
    lang="en",                                  # it, en, fr, de
    referer="https://www.example.com/orders",   # portal [Ritorno] button
)
```

> [!NOTE]
> This is the unique shipment-level lookup, so it always targets a single shipment and is not limited to the last 2 months. `parcel_number_from`, `series_number`, and `departure_depot` are zero-padded to 7, 2, and 3 digits respectively to form `nspediz`.

---

## Project Structure

```
BrtPZ/
├── brt_pz/
│   ├── __init__.py         # Package exports (BrtPZ and schema types)
│   ├── __init__.pyi        # Stub definitions for package exports
│   ├── brt.py              # BrtPZ client implementation (Create, Delete, Tracking)
│   ├── brt.pyi             # Interface typing stubs & docstrings
│   ├── schemas.py          # Dedicated BRT REST API JSON schemas and TypedDicts
│   └── py.typed            # PEP 561 typing marker
├── playground.py           # Interactive test runner with .env support
├── pyproject.toml          # Packaging metadata & setuptools config
├── template.env            # Environment configuration template
└── README.md               # Library documentation
```

---

## Author & License

- **Author**: Nicolas Amadori ([nicolas.amadori02@gmail.com](mailto:nicolas.amadori02@gmail.com))
