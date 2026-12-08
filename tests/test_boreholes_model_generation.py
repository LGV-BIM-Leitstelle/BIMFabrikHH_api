"""
Tests for borehole (Baugrundaufschluss) model generation.

Tasks run in Celery eager mode (see the ``celery_eager_mode`` fixture in
conftest.py), so ``.delay()``/``.get()`` execute in-process without a running
worker or broker. Heavy core dependencies are mocked.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from src.api.ogc_api.services.generate_bim_modells import (
    execute_generate_boreholes_model,
    execute_generate_boreholes_model_rs,
)
from src.api.ogc_api.utils.user_messages import (
    BOREHOLES_AREA_LIMIT_MESSAGE,
    BOREHOLES_IFC_FAILED_MESSAGE,
    NO_BOREHOLE_DATA_MESSAGE,
    NO_BOREHOLES_MESSAGE,
    UNEXPECTED_ERROR_MESSAGE,
)

pytestmark = [pytest.mark.integration, pytest.mark.celery, pytest.mark.borehole]


@pytest.fixture(autouse=True)
def _enable_eager(celery_eager_mode):
    """Run all tasks in this module eagerly (no worker/broker required)."""
    yield


def _sample_records():
    return [
        SimpleNamespace(borehole_id="BDHH_1", aufschlussbezeichnung="B1", projekt="P1"),
    ]


class TestBoreholesModelGeneration:
    """Tests for borehole model generation."""

    def test_successful_boreholes_model_generation(
        self, valid_boreholes_request_params
    ):
        records = _sample_records()
        with patch(
            "src.api.ogc_api.services.generate_bim_modells.DataFetcher.fetch_borehole_data"
        ) as mock_fetch, patch(
            "src.api.ogc_api.services.generate_bim_modells.BoreholeMLProcessor"
        ) as mock_processor, patch(
            "src.api.ogc_api.services.generate_bim_modells.BoreholesGenericApp"
        ) as mock_app:

            mock_fetch.return_value = object()
            mock_processor.return_value.parse.return_value = records
            mock_app.build_ifc.return_value = "/path/to/boreholes.ifc"

            task = execute_generate_boreholes_model.delay(
                valid_boreholes_request_params.model_dump()
            )
            result = task.get(timeout=10)

            mock_fetch.assert_called_once()
            mock_processor.assert_called_once_with()
            mock_processor.return_value.parse.assert_called_once()
            mock_app.build_ifc.assert_called_once()

            assert mock_app.build_ifc.call_args.args[0] == records
            # The WFS delivers EPSG:5555: UTM 32N positions and DHHN92 heights.
            request_params = mock_app.build_ifc.call_args.kwargs["request_params"]
            assert (request_params.source_epsg, request_params.vertical_epsg) == (
                25832,
                5783,
            )
            assert result["model"]["filename"].startswith("Baugrundaufschluesse_")
            assert result["model"]["content_type"] == "application/x-step"

    def test_successful_boreholes_model_rs_generation(
        self, valid_boreholes_request_params
    ):
        records = _sample_records()
        services = "src.api.ogc_api.services.generate_bim_modells"
        with patch(f"{services}.DataFetcher.fetch_borehole_data") as mock_fetch, patch(
            f"{services}.BoreholeMLProcessor"
        ) as mock_processor, patch(f"{services}.BoreholesRustApp") as mock_app:
            mock_fetch.return_value = object()
            mock_processor.return_value.parse.return_value = records
            mock_app.build_ifc.return_value = "/path/to/boreholes.ifc"

            payload = valid_boreholes_request_params.model_dump()
            payload["origin_mode"] = "site"
            result = execute_generate_boreholes_model_rs.delay(payload).get(timeout=10)

            kwargs = mock_app.build_ifc.call_args.kwargs
            assert mock_app.build_ifc.call_args.args[0] == records
            assert (kwargs["source_epsg"], kwargs["vertical_epsg"]) == (25832, 5783)
            assert kwargs["basepoint"] is None
            assert kwargs["origin_mode"] == "site"
            assert result["model"]["filename"].startswith("Baugrundaufschluesse_rs_")

    def test_boreholes_model_without_xml(self, valid_boreholes_request_params):
        with patch(
            "src.api.ogc_api.services.generate_bim_modells.DataFetcher.fetch_borehole_data"
        ) as mock_fetch:
            mock_fetch.return_value = None

            with pytest.raises(ValueError, match=NO_BOREHOLE_DATA_MESSAGE):
                task = execute_generate_boreholes_model.delay(
                    valid_boreholes_request_params.model_dump()
                )
                task.get(timeout=10)

    def test_boreholes_model_empty_umring(self, valid_boreholes_request_params):
        with patch(
            "src.api.ogc_api.services.generate_bim_modells.DataFetcher.fetch_borehole_data"
        ) as mock_fetch, patch(
            "src.api.ogc_api.services.generate_bim_modells.BoreholeMLProcessor"
        ) as mock_processor:
            mock_fetch.return_value = object()
            mock_processor.return_value.parse.return_value = []

            with pytest.raises(ValueError, match=NO_BOREHOLES_MESSAGE):
                task = execute_generate_boreholes_model.delay(
                    valid_boreholes_request_params.model_dump()
                )
                task.get(timeout=10)

    def test_boreholes_model_ifc_write_failure(self, valid_boreholes_request_params):
        with patch(
            "src.api.ogc_api.services.generate_bim_modells.DataFetcher.fetch_borehole_data"
        ) as mock_fetch, patch(
            "src.api.ogc_api.services.generate_bim_modells.BoreholeMLProcessor"
        ) as mock_processor, patch(
            "src.api.ogc_api.services.generate_bim_modells.BoreholesGenericApp"
        ) as mock_app:

            mock_fetch.return_value = object()
            mock_processor.return_value.parse.return_value = _sample_records()
            mock_app.build_ifc.return_value = None

            with pytest.raises(ValueError, match=BOREHOLES_IFC_FAILED_MESSAGE):
                task = execute_generate_boreholes_model.delay(
                    valid_boreholes_request_params.model_dump()
                )
                task.get(timeout=10)

    def test_boreholes_model_umring_too_large(self, valid_boreholes_request_params):
        params = valid_boreholes_request_params.model_copy(deep=True)
        params.bbox.max_x = params.bbox.min_x + 0.1
        params.bbox.max_y = params.bbox.min_y + 0.1

        with pytest.raises(ValueError, match=BOREHOLES_AREA_LIMIT_MESSAGE):
            task = execute_generate_boreholes_model.delay(params.model_dump())
            task.get(timeout=10)

    def test_boreholes_model_exception_handling(self, valid_boreholes_request_params):
        with patch(
            "src.api.ogc_api.services.generate_bim_modells.DataFetcher.fetch_borehole_data"
        ) as mock_fetch:
            mock_fetch.side_effect = Exception("WFS unreachable")

            with pytest.raises(ValueError, match=UNEXPECTED_ERROR_MESSAGE):
                task = execute_generate_boreholes_model.delay(
                    valid_boreholes_request_params.model_dump()
                )
                task.get(timeout=10)
