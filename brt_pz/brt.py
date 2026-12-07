from __future__ import annotations

import base64
import logging
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import urlencode

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

from .schemas import (
    Account,
    ActualSender,
    CreateData,
    CreateResult,
    DeleteResult,
    Label,
    LabelParameters,
    ParcelIDResult,
    ReturnShipmentConsignee,
)


class BrtPZ:
    """Python client library for BRT (Bartolini) REST API Shipments (v1)."""

    _BASE_URL: ClassVar[str] = "https://api.brt.it/rest/v1"
    _VAS_BASE_URL: ClassVar[str] = "https://vas.brt.it/vas"
    _VAS_DETAIL_ENDPOINT: ClassVar[str] = "sped_det_show.hsm"
    _VAS_LANGUAGES: ClassVar[frozenset[str]] = frozenset({"it", "en", "fr", "de"})

    def __init__(
        self,
        user_id: str,
        password: str,
        customer_code: int | None = None,
        departure_depot: int | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        """Initialize the BRT API Shipment client.

        :param user_id: BRT API User ID (userID).
        :param password: BRT API Password.
        :param customer_code: Default sender customer code (codice cliente mittente).
        :param departure_depot: Default departure depot (filiale di partenza, 3 digits).
        :param logger: Optional logger instance for recording API warnings and errors.
        """
        if not user_id:
            raise ValueError("'user_id' must be provided.")
        if not isinstance(user_id, str):
            raise TypeError(f"'user_id' must be a str, got {type(user_id).__name__}.")
        if not password:
            raise ValueError("'password' must be provided.")
        if not isinstance(password, str):
            raise TypeError(f"'password' must be a str, got {type(password).__name__}.")

        self._user_id: str = user_id
        self._password: str = password

        if customer_code is not None and not isinstance(customer_code, int):
            raise TypeError(f"'customer_code' must be an int, got {type(customer_code).__name__}.")
        self._customer_code: int | None = customer_code

        if departure_depot is not None and not isinstance(departure_depot, int):
            raise TypeError(f"'departure_depot' must be an int, got {type(departure_depot).__name__}.")
        self._departure_depot: int | None = departure_depot

        self._logger: logging.Logger = logger if logger is not None else logging.getLogger("brt_pz")
        self._session: requests.Session = requests.Session()
        self._setup_session_retries()
        self._initialize_brt_headers()

    @property
    def user_id(self) -> str:
        """Return configured BRT user ID."""
        return self._user_id

    @property
    def customer_code(self) -> int | None:
        """Return default sender customer code."""
        return self._customer_code

    @property
    def departure_depot(self) -> int | None:
        """Return default departure depot code."""
        return self._departure_depot

    @property
    def base_url(self) -> str:
        """Return the active base URL."""
        return self._BASE_URL

    def _setup_session_retries(self) -> None:
        """Configure automatic retry behavior with exponential backoff for transient HTTP errors."""
        retries = Retry(
            total=3,
            backoff_factor=1.0,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=None,
            raise_on_status=False,
            respect_retry_after_header=True,
        )
        adapter = HTTPAdapter(max_retries=retries)
        self._session.mount("https://", adapter)
        self._session.mount("http://", adapter)

    def _initialize_brt_headers(self) -> None:
        """Configure default HTTP headers for BRT REST APIs.

        BRT API authentication is performed in the request body ('account' field);
        standard UTF-8 JSON headers are used at the transport layer.
        """
        self._headers: dict[str, str] = {
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
        }
        self._session.headers.update(self._headers)

    def close(self) -> None:
        """Close the underlying requests.Session and release connection pool resources."""
        self._session.close()

    def __enter__(self) -> BrtPZ:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def _build_account(self) -> Account:
        """Build the standard account authentication dictionary for request payloads."""
        return {
            "userID": self._user_id,
            "password": self._password,
        }

    def _request(
        self,
        method: str,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any | None = None,
        headers: dict[str, str] | None = None,
        expected_status: int | tuple[int, ...] = (200, 201),
        error_context: str = "an operation on BRT API",
    ) -> requests.Response | None:
        """Internal helper to execute HTTP requests with standardized headers and error logging."""
        url = endpoint if endpoint.startswith("http") else f"{self._BASE_URL}/{endpoint.lstrip('/')}"
        valid_statuses = (expected_status,) if isinstance(expected_status, int) else expected_status

        req_headers = dict(self._headers)
        if headers:
            req_headers.update(headers)

        try:
            r = self._session.request(
                method=method.upper(),
                url=url,
                headers=req_headers,
                params=params,
                json=json,
            )
        except requests.RequestException as e:
            self._logger.error(f"Network error during {error_context}: {e}")
            return None

        if r.status_code not in valid_statuses:
            self._logger.error(
                f"HTTP {r.status_code} during {error_context}.\nResponse Body: {r.text}"
            )
            return None

        return r

    def _log_execution_message(self, response_data: dict[str, Any], operation_name: str) -> None:
        """Inspect and log executionMessage diagnostics from a BRT response."""
        exec_message = response_data.get("executionMessage", {})
        code = exec_message.get("code")
        severity = exec_message.get("severity", "INFO")
        code_desc = exec_message.get("codeDesc", "")
        message = exec_message.get("message", "")

        if code is not None:
            if code < 0:
                self._logger.error(
                    f"BRT {operation_name} failed [Code {code} / {severity}]: {code_desc} - {message}"
                )
            elif code > 0:
                self._logger.warning(
                    f"BRT {operation_name} succeeded with warning [Code {code} / {severity}]: {code_desc} - {message}"
                )
            else:
                self._logger.info(f"BRT {operation_name} succeeded: {code_desc}")

    # =========================================================================
    # 1. SHIPMENT CREATION (POST /shipment)
    # =========================================================================

    def create_shipment(
        self,
        shipment_data: CreateData,
        *,
        is_label_required: str = "0",
        label_parameters: LabelParameters | None = None,
        actual_sender: ActualSender | None = None,
        return_shipment_consignee: ReturnShipmentConsignee | None = None,
    ) -> CreateResult | None:
        """Create a new consignment / shipment in BRT (POST /rest/v1/shipments/shipment).

        Performs:
        1. Routing calculation
        2. Optional parcel label printing (PDF/ZPL Base64)
        3. Shipment creation in the BRT system (Disk B)

        :param shipment_data: Shipment data dictionary (fields of `createData`).
        :param is_label_required: Whether to request parcel labels ('1' or '0').
        :param label_parameters: Parameters for label generation (format, offset, borders).
        :param actual_sender: Real sender details (used for Shop to Shop B13 / Shop to Home B14).
        :param return_shipment_consignee: Return consignee details (used for B13 / B14).
        :return: Parsed `createResult` dictionary containing `createResponse`, or None on network/HTTP error.
        """
        payload: dict[str, Any] = {}

        if "createData" in shipment_data:
            payload = dict(shipment_data)
            create_data: dict[str, Any] = dict(payload.get("createData", {}))
        else:
            create_data = dict(shipment_data)

        # Inject default senderCustomerCode if not provided
        if self._customer_code is not None and "senderCustomerCode" not in create_data:
            create_data["senderCustomerCode"] = self._customer_code

        # Inject default departureDepot if not provided
        if self._departure_depot is not None and "departureDepot" not in create_data:
            create_data["departureDepot"] = self._departure_depot

        # Inject default isCODMandatory if not provided (BRT requires '0' or '1')
        if "isCODMandatory" not in create_data or not create_data["isCODMandatory"]:
            create_data["isCODMandatory"] = "1" if create_data.get("cashOnDelivery") else "0"

        # Inject authentication account
        if "account" not in payload:
            payload["account"] = self._build_account()

        payload["createData"] = create_data

        # Determine label requirements ('1' or '0')
        req_label = "1" if (str(is_label_required).lower() in ("1", "true") or label_parameters is not None) else "0"
        if "isLabelRequired" not in payload:
            payload["isLabelRequired"] = req_label

        if label_parameters is not None and "labelParameters" not in payload:
            payload["labelParameters"] = label_parameters
        elif payload.get("isLabelRequired") == "1" and "labelParameters" not in payload:
            payload["labelParameters"] = {
                "outputType": "PDF",
                "offsetX": "0",
                "offsetY": "0",
                "isBorderRequired": "0",
                "isLogoRequired": "0",
                "isBarcodeControlRowRequired": "0",
            }

        if actual_sender is not None and "actualSender" not in payload:
            payload["actualSender"] = actual_sender

        if return_shipment_consignee is not None and "returnShipmentConsignee" not in payload:
            payload["returnShipmentConsignee"] = return_shipment_consignee

        endpoint = "/shipments/shipment"
        response = self._request(
            method="POST",
            endpoint=endpoint,
            json=payload,
            expected_status=(200, 201),
            error_context="shipment creation",
        )

        if response is None:
            return None

        try:
            result: dict[str, Any] = response.json()
        except ValueError as e:
            self._logger.error(f"Failed to parse JSON response during shipment creation: {e}")
            return None

        self._log_execution_message(result.get("createResponse", {}), "shipment creation")
        return result

    # =========================================================================
    # 2. SHIPMENT DELETION (PUT /delete)
    # =========================================================================

    def delete_shipment(
        self,
        numeric_sender_reference: int,
        alphanumeric_sender_reference: str = "",
        *,
        sender_customer_code: int | None = None,
    ) -> DeleteResult | None:
        """Cancel an uncollected BRT shipment (PUT /rest/v1/shipments/delete).

        Note: As specified by BRT, this service must be invoked at least 5 minutes
        after receiving the positive response from `create_shipment`.
        A shipment can be deleted as long as it has not yet been taken in charge by
        the BRT departure depot.

        :param numeric_sender_reference: Numeric sender reference (riferimento numerico mittente).
        :param alphanumeric_sender_reference: Alphanumeric sender reference (riferimento alfanumerico
            mittente, case-sensitive).
        :param sender_customer_code: Sender customer code (defaults to client's configured `customer_code`).
        :return: Parsed `deleteResult` dictionary containing `deleteResponse`, or None on network/HTTP error.
        """
        cust_code = sender_customer_code if sender_customer_code is not None else self._customer_code
        if cust_code is None:
            raise ValueError(
                "senderCustomerCode is mandatory for shipment deletion. "
                "Set it on client initialization or pass 'sender_customer_code'."
            )
        if not isinstance(cust_code, int):
            raise TypeError(f"'senderCustomerCode' must be an int, got {type(cust_code).__name__}.")

        if numeric_sender_reference is None:
            raise ValueError("numericSenderReference is mandatory for shipment deletion.")
        if not isinstance(numeric_sender_reference, int):
            raise TypeError(
                f"'numericSenderReference' must be an int, got {type(numeric_sender_reference).__name__}."
            )
        if not isinstance(alphanumeric_sender_reference, str):
            raise TypeError(
                f"'alphanumericSenderReference' must be a str, got {type(alphanumeric_sender_reference).__name__}."
            )

        payload: dict[str, Any] = {
            "account": self._build_account(),
            "deleteData": {
                "senderCustomerCode": cust_code,
                "numericSenderReference": numeric_sender_reference,
                "alphanumericSenderReference": alphanumeric_sender_reference,
            },
        }

        endpoint = "/shipments/delete"
        response = self._request(
            method="PUT",
            endpoint=endpoint,
            json=payload,
            expected_status=(200, 201),
            error_context="shipment deletion",
        )

        if response is None:
            return None

        try:
            result: dict[str, Any] = response.json()
        except ValueError as e:
            self._logger.error(f"Failed to parse JSON response during shipment deletion: {e}")
            return None

        self._log_execution_message(result.get("deleteResponse", {}), "shipment deletion")
        return result

    # =========================================================================
    # 3. TRACKING API (GET /tracking/parcelID/{parcelID})
    # =========================================================================

    def get_tracking_by_parcel_id(self, parcel_id: str) -> ParcelIDResult | None:
        """Retrieve tracking information for a shipment parcel (GET /rest/v1/tracking/parcelID/{parcelID}).

        Queries the BRT tracking service using the parcel identifier (segnacollo)
        returned by `create_shipment`.

        :param parcel_id: BRT parcel identifier (segnacollo, up to 35 characters).
        :return: Parsed `ParcelIDResult` dictionary containing `ttParcelIdResponse`, or None on network/HTTP error.
        """
        if not parcel_id:
            raise ValueError("'parcel_id' must be provided.")
        if not isinstance(parcel_id, str):
            raise TypeError(f"'parcel_id' must be a str, got {type(parcel_id).__name__}.")

        cleaned_parcel_id = parcel_id.strip()
        if not cleaned_parcel_id:
            raise ValueError("'parcel_id' must not be empty.")

        endpoint = f"/tracking/parcelID/{cleaned_parcel_id}"
        tracking_headers = {
            "userID": self._user_id,
            "password": self._password,
        }

        response = self._request(
            method="GET",
            endpoint=endpoint,
            headers=tracking_headers,
            expected_status=(200, 201),
            error_context="parcel tracking retrieval",
        )

        if response is None:
            return None

        try:
            result: dict[str, Any] = response.json()
        except ValueError as e:
            self._logger.error(f"Failed to parse JSON response during tracking retrieval: {e}")
            return None

        self._log_execution_message(result.get("ttParcelIdResponse", {}), "tracking retrieval")
        return result

    # =========================================================================
    # 4. TRACKING LINK GENERATION (BRT VAS WEB PORTAL)
    # =========================================================================

    @staticmethod
    def _build_shipment_number(
        parcel_number_from: str,
        series_number: int,
        departure_depot: int,
    ) -> str:
        """Compose the 12-digit BRT shipment number (``nspediz``)."""
        if not isinstance(parcel_number_from, str):
            raise TypeError(
                "'parcel_number_from' must be a str, got "
                f"{type(parcel_number_from).__name__}."
            )

        progressive = parcel_number_from.strip()
        if not progressive:
            raise ValueError("'parcel_number_from' must not be empty.")
        if not progressive.isdigit():
            raise ValueError(
                "'parcel_number_from' must contain only digits, got "
                f"{parcel_number_from!r}."
            )
        if len(progressive) > 7:
            raise ValueError(
                "'parcel_number_from' must be at most 7 digits, got "
                f"{len(progressive)}."
            )

        if isinstance(series_number, bool) or not isinstance(series_number, int):
            raise TypeError(
                "'series_number' must be an int, got "
                f"{type(series_number).__name__}."
            )
        if not 0 <= series_number <= 99:
            raise ValueError(
                f"'series_number' must be between 0 and 99, got {series_number}."
            )

        if isinstance(departure_depot, bool) or not isinstance(departure_depot, int):
            raise TypeError(
                "'departure_depot' must be an int, got "
                f"{type(departure_depot).__name__}."
            )
        if not 0 <= departure_depot <= 999:
            raise ValueError(
                f"'departure_depot' must be between 0 and 999, got {departure_depot}."
            )

        return f"{departure_depot:03d}{series_number:02d}{progressive.zfill(7)}"

    def get_tracking_link(
        self,
        parcel_number_from: str,
        series_number: int,
        departure_depot: int,
        *,
        lang: str | None = None,
        referer: str | None = None,
    ) -> str:
        """Build a direct tracking link for a BRT shipment on the VAS web portal.

        This uses the unique 12-digit BRT shipment number (``nspediz``), which is
        composed of the ``createResponse`` fields returned by ``create_shipment``:

        * ``departureDepot`` - departure branch code, 3 digits
        * ``seriesNumber`` - client series number, 2 digits
        * ``parcelNumberFrom`` - progressive parcel number, 7 digits

        Unlike sender-reference and customer-parcel searches, this lookup is not
        limited to shipments from the last 2 months and always targets one shipment.

        :param parcel_number_from: Progressive parcel number
            (``createResponse.parcelNumberFrom``); zero-padded to 7 digits.
        :param series_number: Client series number
            (``createResponse.seriesNumber``); zero-padded to 2 digits.
        :param departure_depot: Departure branch code
            (``createResponse.departureDepot``); zero-padded to 3 digits.
        :param lang: Optional portal language: ``it``, ``en``, ``fr`` or ``de``.
        :param referer: Optional URL opened when the user clicks the portal's
            ``[Ritorno]`` (Back) button.
        :return: Complete tracking URL pointing to the BRT VAS portal.
        """
        nspediz = self._build_shipment_number(
            parcel_number_from=parcel_number_from,
            series_number=series_number,
            departure_depot=departure_depot,
        )

        params: dict[str, str] = {"nspediz": nspediz}

        if lang is not None:
            if not isinstance(lang, str):
                raise TypeError(f"'lang' must be a str, got {type(lang).__name__}.")
            normalized_lang = lang.strip().lower()
            if normalized_lang not in self._VAS_LANGUAGES:
                allowed = ", ".join(sorted(self._VAS_LANGUAGES))
                raise ValueError(f"'lang' must be one of: {allowed}.")
            params["lang"] = normalized_lang

        if referer is not None:
            if not isinstance(referer, str):
                raise TypeError(f"'referer' must be a str, got {type(referer).__name__}.")
            if not referer.strip():
                raise ValueError("'referer' must not be empty.")
            params["referer"] = referer

        return (
            f"{self._VAS_BASE_URL}/{self._VAS_DETAIL_ENDPOINT}?"
            f"{urlencode(params)}"
        )

    # =========================================================================
    # 5. LABEL UTILITIES
    # =========================================================================

    @staticmethod
    def get_label_bytes(label: Label | str, *, digital: bool = False) -> bytes:
        """Decode a Base64-encoded label stream into raw bytes.

        :param label: `Label` dictionary from `createResult`, or a raw Base64 string.
        :param digital: If True, decodes the `streamDigitalLabel` (PNG 2D code) instead of `stream`.
        :return: Decoded binary data (e.g. PDF bytes, ZPL string bytes, or PNG bytes).
        """
        if isinstance(label, dict):
            key = "streamDigitalLabel" if digital else "stream"
            stream_str = str(label.get(key, ""))
        else:
            stream_str = str(label)

        return base64.b64decode(stream_str)

    @classmethod
    def get_label_text(
        cls,
        label: Label | str,
        encoding: str = "utf-8",
        errors: str = "replace",
    ) -> str:
        """Decode a Base64-encoded ZPL label stream into a text string.

        :param label: `Label` dictionary from `createResult`, or a raw Base64 string.
        :param encoding: Text encoding (default: 'utf-8').
        :param errors: Error handling scheme for decoding.
        :return: Decoded ZPL command string.
        """
        return cls.get_label_bytes(label).decode(encoding, errors=errors)

    @classmethod
    def save_label(
        cls,
        label: Label | str,
        output_path: str | Path,
        *,
        digital: bool = False,
    ) -> Path:
        """Decode and save a parcel label to a local file.

        :param label: `Label` dictionary from `createResult`, or a raw Base64 string.
        :param output_path: Destination file path (e.g. 'label.pdf' or 'label.png').
        :param digital: If True, saves `streamDigitalLabel` (PNG QR code).
        :return: Path object of the saved file.
        """
        data = cls.get_label_bytes(label, digital=digital)
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path
