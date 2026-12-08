"""Tests for the client inputs of a process (``ProcessInputs``)."""

import pytest
from BIMFabrikHH_core.data_models.params_tree import RequestParams
from pydantic import ValidationError

from src.api.ogc_api.models.process_inputs import ProcessInputs

BBOX = {"min_x": 9.9756, "min_y": 53.5522, "max_x": 9.9789, "max_y": 53.5536}


def test_fields_are_core_request_params_without_api_set_codes():
    """New core fields must be added here too; the API sets the two source codes."""
    assert set(ProcessInputs.model_fields) == set(RequestParams.model_fields) - {
        "source_epsg",
        "vertical_epsg",
    }


@pytest.mark.parametrize("field", ["source_epsg", "vertical_epsg"])
def test_api_set_codes_are_rejected(field):
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        ProcessInputs(bbox=BBOX, **{field: 25832})


def test_output_epsg_must_be_projected():
    with pytest.raises(ValidationError, match="not a 2D projected"):
        ProcessInputs(bbox=BBOX, output_epsg=4326)


def test_to_request_params_sets_the_fetch_crs():
    request_params = ProcessInputs(bbox=BBOX, output_epsg=10285).to_request_params(
        25832, 7837
    )
    assert isinstance(request_params, RequestParams)
    assert (
        request_params.source_epsg,
        request_params.output_epsg,
        request_params.vertical_epsg,
    ) == (25832, 10285, 7837)
    assert request_params.bbox_as_wgs84_tuple == tuple(BBOX.values())


def test_basepoint_is_checked_in_the_fetch_crs_without_output_epsg():
    inputs = ProcessInputs(bbox=BBOX, basepoint={"x": 5933559.0, "y": 565012.0})
    with pytest.raises(ValidationError, match="area of use of EPSG:25832"):
        inputs.to_request_params(25832)


def test_basepoint_is_checked_in_the_output_crs():
    gk = {"x": 3565126.05, "y": 5935974.38, "z": 7.5}
    ProcessInputs(bbox=BBOX, output_epsg=10285, basepoint=gk).to_request_params(25832)
    with pytest.raises(ValidationError, match="area of use of EPSG:25832"):
        ProcessInputs(bbox=BBOX, basepoint=gk).to_request_params(25832)


def test_origin_mode_reaches_request_params():
    assert ProcessInputs(bbox=BBOX).to_request_params(25832).origin_mode == "absolute"
    request_params = ProcessInputs(bbox=BBOX, origin_mode="site").to_request_params(
        25832
    )
    assert request_params.origin_mode == "site"


def _origin_mode_slider(value):
    return [
        {
            "containerId": "origin_mode",
            "components": {
                "origin_mode": {"title": "Koordinaten im IFC", "value": value}
            },
        }
    ]


@pytest.mark.parametrize(
    ("value", "origin_mode"), [(1, "absolute"), (2, "map_conversion"), (3, "site")]
)
def test_origin_mode_slider_of_the_portal_reaches_request_params(value, origin_mode):
    request_params = ProcessInputs(
        bbox=BBOX, containers=_origin_mode_slider(value)
    ).to_request_params(25832)
    assert request_params.origin_mode == origin_mode


def test_origin_mode_slider_must_be_1_to_3():
    with pytest.raises(ValidationError, match="slider"):
        ProcessInputs(bbox=BBOX, containers=_origin_mode_slider(4))


def test_basepoint_reaches_request_params():
    request_params = ProcessInputs(
        bbox=BBOX, basepoint={"x": 565012.0, "y": 5933559.0}
    ).to_request_params(25832)
    assert request_params.basepoint_xyz == (565012.0, 5933559.0, 0.0)
