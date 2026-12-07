"""
Tests for tree model generation functionality.

Tasks run in Celery eager mode (see the ``celery_eager_mode`` fixture in
conftest.py), so ``.delay()``/``.get()`` execute in-process without a running
worker or broker. Heavy core dependencies are mocked.
"""

from unittest.mock import Mock, patch

import pytest
from BIMFabrikHH_core.data_models.params_bbox import BoundingBoxParams
from BIMFabrikHH_core.data_models.params_tree import Component, Container

from src.api.config.settings import api_settings
from src.api.ogc_api.models.process_inputs import ProcessInputs
from src.api.ogc_api.services.generate_bim_modells import (
    execute_generate_tree_model,
    execute_generate_tree_model_rs,
)
from src.api.ogc_api.utils.user_messages import (
    AREA_LIMIT_MESSAGE,
    NO_TREES_MESSAGE,
    UNEXPECTED_ERROR_MESSAGE,
)

# Integration-style tests that exercise the full task in eager mode.
pytestmark = [pytest.mark.integration, pytest.mark.celery, pytest.mark.tree]


@pytest.fixture(autouse=True)
def _enable_eager(celery_eager_mode):
    """Run all tasks in this module eagerly (no worker/broker required)."""
    yield


@pytest.fixture
def valid_request_params():
    """Valid request parameters for tree model generation."""
    container = Container(
        containerTitle="Trees_Container",
        containerId="trees_standard",
        components={
            "description": Component(
                title="Description", value="Hamburg Trees Component"
            ),
            "type": Component(title="Data Type", value="Tree Inventory"),
        },
    )

    return ProcessInputs(
        bbox=BoundingBoxParams(
            min_x=9.9756, min_y=53.5522, max_x=9.9789, max_y=53.5536
        ),
        containers=[container],
    )


@pytest.fixture
def sample_tree_data():
    """Sample tree data for testing."""
    return {
        "features": [
            {
                "geometry": {"coordinates": [9.976, 53.553], "type": "Point"},
                "properties": {"baumart": "Oak", "hoehe": 15.5},
            },
            {
                "geometry": {"coordinates": [9.977, 53.554], "type": "Point"},
                "properties": {"baumart": "Maple", "hoehe": 12.0},
            },
        ]
    }


class TestTreeModelGeneration:
    """Tests for tree model generation."""

    def test_successful_tree_model_generation(
        self, valid_request_params, sample_tree_data
    ):
        """Test successful tree model generation."""
        with patch(
            "src.api.ogc_api.services.generate_bim_modells.DataFetcher"
        ) as mock_fetcher_class, patch(
            "src.api.ogc_api.services.generate_bim_modells.DataProcessor"
        ) as mock_processor, patch(
            "src.api.ogc_api.services.generate_bim_modells.dataframe_to_records"
        ) as mock_to_records, patch(
            "src.api.ogc_api.services.generate_bim_modells.tree_crown_detail_from_containers"
        ), patch(
            "src.api.ogc_api.services.generate_bim_modells.extract_psets_basepoint"
        ) as mock_psets, patch(
            "src.api.ogc_api.services.generate_bim_modells.tree_dgm_tiles",
            return_value=(["dgm_tile.tif"], "/dgm"),
        ), patch(
            "src.api.ogc_api.services.generate_bim_modells.TreesGenericApp"
        ) as mock_app:

            # Mock dependencies
            mock_fetcher_class.fetch_tree_data.return_value = sample_tree_data
            mock_processor.raw_data_to_dataframe.return_value = Mock(empty=False)
            mock_to_records.return_value = [{"tree": "record"}]
            mock_psets.return_value = []

            # Execute task (runs eagerly in-process)
            task = execute_generate_tree_model.delay(valid_request_params.model_dump())
            result = task.get(timeout=10)

            # Verify the IFC build was invoked and the result structure is correct
            mock_app.build_ifc.assert_called_once()
            # Tree Z sampled from the DGM tiles is DHHN2016.
            build_kwargs = mock_app.build_ifc.call_args.kwargs
            assert (build_kwargs["source_epsg"], build_kwargs["vertical_epsg"]) == (
                api_settings.api_default_epsg,
                7837,
            )
            assert build_kwargs["basepoint"] is None
            assert "model" in result
            assert result["model"]["filename"].startswith("Baeume_")
            assert result["model"]["content_type"] == "application/x-step"
            assert "url-http" in result["model"]
            assert "url-https" in result["model"]

    def test_tree_model_no_trees_found(self, valid_request_params, sample_tree_data):
        """Test tree model generation when no trees are found in the bounding box."""
        with patch(
            "src.api.ogc_api.services.generate_bim_modells.DataFetcher"
        ) as mock_fetcher_class, patch(
            "src.api.ogc_api.services.generate_bim_modells.DataProcessor"
        ) as mock_processor:

            # Data is fetched but the resulting dataframe is empty
            mock_fetcher_class.fetch_tree_data.return_value = sample_tree_data
            mock_processor.raw_data_to_dataframe.return_value = Mock(empty=True)

            with pytest.raises(ValueError, match=NO_TREES_MESSAGE):
                execute_generate_tree_model.delay(
                    valid_request_params.model_dump()
                ).get()

    def test_tree_model_area_limit(self, valid_request_params, assert_task_failed):
        """A bbox larger than 1 km² is rejected before tree data is fetched."""
        payload = valid_request_params.model_dump()
        payload["bbox"] = {
            "min_x": 9.96,
            "min_y": 53.54,
            "max_x": 10.00,
            "max_y": 53.56,
        }
        with patch(
            "src.api.ogc_api.services.generate_bim_modells.DataFetcher"
        ) as mock_fetcher_class:
            assert_task_failed(
                execute_generate_tree_model,
                payload,
                match=AREA_LIMIT_MESSAGE,
                exc_type="ValueError",
            )
            mock_fetcher_class.fetch_tree_data.assert_not_called()

    def test_tree_model_exception_handling(
        self, valid_request_params, assert_task_failed
    ):
        """Test tree model generation exception handling."""
        with patch(
            "src.api.ogc_api.services.generate_bim_modells.DataFetcher"
        ) as mock_fetcher_class:
            # Mock dependency to raise exception
            mock_fetcher_class.fetch_tree_data.side_effect = Exception("Network error")

            # Task records a FAILURE state carrying the underlying error message
            assert_task_failed(
                execute_generate_tree_model,
                valid_request_params.model_dump(),
                match=UNEXPECTED_ERROR_MESSAGE,
                exc_type="ValueError",
            )

    def test_tree_model_rs_exception_handling(
        self, valid_request_params, assert_task_failed
    ):
        """Test tree model (rs) generation exception handling."""
        with patch(
            "src.api.ogc_api.services.generate_bim_modells.DataFetcher"
        ) as mock_fetcher_class:
            # Mock dependency to raise exception
            mock_fetcher_class.fetch_tree_data.side_effect = Exception("Rust error")

            # The exception must propagate so Celery stores a readable failure.
            # Swallowing it into a FAILURE state without exc_type made
            # GET /ogc/jobs/{jobId} answer 500 instead of the job status.
            assert_task_failed(
                execute_generate_tree_model_rs,
                valid_request_params.model_dump(),
                match=UNEXPECTED_ERROR_MESSAGE,
                exc_type="ValueError",
            )

    @pytest.mark.parametrize(
        "invalid_input",
        [
            {"invalid": "data"},
            {"bbox": "not_a_dict"},
            {"bbox": {"min_x": "not_a_number"}},
            {},
        ],
    )
    def test_tree_model_invalid_input(self, invalid_input, assert_task_failed):
        """Test tree model generation with invalid input data."""
        # Invalid input fails validation and is recorded as a FAILURE state
        assert_task_failed(execute_generate_tree_model, invalid_input)

    @pytest.mark.parametrize(
        "task, app_name",
        [
            (execute_generate_tree_model, "TreesGenericApp"),
            (execute_generate_tree_model_rs, "TreesRustApp"),
        ],
    )
    def test_entered_basepoint_reaches_the_app(
        self, valid_request_params, sample_tree_data, task, app_name
    ):
        """The trees apps take single kwargs, so the task must pass the Nullpunkt and origin_mode on."""
        payload = valid_request_params.model_dump()
        payload["basepoint"] = {"x": 565012.0, "y": 5933559.0}
        payload["origin_mode"] = "map_conversion"
        services = "src.api.ogc_api.services.generate_bim_modells"
        with patch(f"{services}.DataFetcher") as mock_fetcher_class, patch(
            f"{services}.DataProcessor"
        ) as mock_processor, patch(
            f"{services}.dataframe_to_records", return_value=[{"tree": "record"}]
        ), patch(
            f"{services}.tree_crown_detail_from_containers"
        ), patch(
            f"{services}.extract_psets_basepoint", return_value=[]
        ), patch(
            f"{services}.tree_dgm_tiles", return_value=(None, None)
        ), patch(
            f"{services}.{app_name}"
        ) as mock_app:
            mock_fetcher_class.fetch_tree_data.return_value = sample_tree_data
            mock_processor.raw_data_to_dataframe.return_value = Mock(empty=False)

            task.delay(payload).get(timeout=10)

        assert mock_app.build_ifc.call_args.kwargs["basepoint"] == (
            565012.0,
            5933559.0,
            0.0,
        )
        assert mock_app.build_ifc.call_args.kwargs["origin_mode"] == "map_conversion"

    @pytest.mark.parametrize(
        "task, app_name",
        [
            (execute_generate_tree_model, "TreesGenericApp"),
            (execute_generate_tree_model_rs, "TreesRustApp"),
        ],
    )
    def test_form_psets_reach_the_nullpunkt_of_the_app(
        self, valid_request_params, sample_tree_data, task, app_name
    ):
        """Both trees apps get the Nullpunkt psets entered in the form."""
        payload = valid_request_params.model_dump()
        payload["containers"] = [
            {
                "containerId": "Pset_Modellinformation",
                "containerTitle": "Pset_Modellinformation",
                "components": {
                    "projektname": {"title": "_Projektname", "value": "Elbbrücke"}
                },
            }
        ]
        services = "src.api.ogc_api.services.generate_bim_modells"
        with patch(f"{services}.DataFetcher") as mock_fetcher_class, patch(
            f"{services}.DataProcessor"
        ) as mock_processor, patch(
            f"{services}.dataframe_to_records", return_value=[{"tree": "record"}]
        ), patch(
            f"{services}.tree_crown_detail_from_containers"
        ), patch(
            f"{services}.tree_dgm_tiles", return_value=(None, None)
        ), patch(
            f"{services}.{app_name}"
        ) as mock_app:
            mock_fetcher_class.fetch_tree_data.return_value = sample_tree_data
            mock_processor.raw_data_to_dataframe.return_value = Mock(empty=False)

            task.delay(payload).get(timeout=10)

        assert mock_app.build_ifc.call_args.kwargs["basepoint_psets"] == {
            "Pset_Modellinformation": {"_Projektname": "Elbbrücke"}
        }

    def test_project_info_reaches_the_rust_app(
        self, valid_request_params, sample_tree_data
    ):
        """IfcProject and IfcSite are named as entered in the Projektinformationen."""
        payload = valid_request_params.model_dump()
        payload["containers"] = [
            {
                "containerId": "Projektinformationen",
                "containerTitle": "Projektinformationen",
                "components": {
                    "projectname": {"title": "IfcProject", "value": "Elbbrücke"},
                    "ifc_site": {"title": "IfcSite", "value": "Wilhelmsburg"},
                },
            }
        ]
        services = "src.api.ogc_api.services.generate_bim_modells"
        with patch(f"{services}.DataFetcher") as mock_fetcher_class, patch(
            f"{services}.DataProcessor"
        ) as mock_processor, patch(
            f"{services}.dataframe_to_records", return_value=[{"tree": "record"}]
        ), patch(
            f"{services}.tree_crown_detail_from_containers"
        ), patch(
            f"{services}.tree_dgm_tiles", return_value=(None, None)
        ), patch(
            f"{services}.TreesRustApp"
        ) as mock_app:
            mock_fetcher_class.fetch_tree_data.return_value = sample_tree_data
            mock_processor.raw_data_to_dataframe.return_value = Mock(empty=False)

            execute_generate_tree_model_rs.delay(payload).get(timeout=10)

        kwargs = mock_app.build_ifc.call_args.kwargs
        assert (kwargs["project_name"], kwargs["site_name"]) == (
            "Elbbrücke",
            "Wilhelmsburg",
        )


class TestTreeModelIntegration:
    """Integration tests for tree model generation."""

    @pytest.mark.integration
    def test_tree_model_integration(self, valid_request_params, sample_tree_data):
        """Integration test for tree model generation with mocked external dependencies."""
        with patch(
            "src.api.ogc_api.services.generate_bim_modells.DataFetcher"
        ) as mock_fetcher_class, patch(
            "src.api.ogc_api.services.generate_bim_modells.DataProcessor"
        ) as mock_processor, patch(
            "src.api.ogc_api.services.generate_bim_modells.dataframe_to_records"
        ) as mock_to_records, patch(
            "src.api.ogc_api.services.generate_bim_modells.tree_crown_detail_from_containers"
        ), patch(
            "src.api.ogc_api.services.generate_bim_modells.extract_psets_basepoint"
        ) as mock_psets, patch(
            "src.api.ogc_api.services.generate_bim_modells.TreesGenericApp"
        ) as mock_app:

            # Mock external dependencies
            mock_fetcher_class.fetch_tree_data.return_value = sample_tree_data
            mock_processor.raw_data_to_dataframe.return_value = Mock(empty=False)
            mock_to_records.return_value = [{"tree": "record"}]
            mock_psets.return_value = []

            # Execute task
            task = execute_generate_tree_model.delay(valid_request_params.model_dump())
            result = task.get(timeout=10)

            # Verify integration
            mock_fetcher_class.fetch_tree_data.assert_called_once()
            mock_app.build_ifc.assert_called_once()

            # Verify result
            assert "model" in result
            assert result["model"]["filename"].startswith("Baeume_")


@pytest.mark.slow
def test_task_execution_performance(valid_request_params, sample_tree_data):
    """Test that task execution completes within reasonable time."""
    import time

    with patch(
        "src.api.ogc_api.services.generate_bim_modells.DataFetcher"
    ) as mock_fetcher_class, patch(
        "src.api.ogc_api.services.generate_bim_modells.DataProcessor"
    ) as mock_processor, patch(
        "src.api.ogc_api.services.generate_bim_modells.dataframe_to_records"
    ) as mock_to_records, patch(
        "src.api.ogc_api.services.generate_bim_modells.tree_crown_detail_from_containers"
    ), patch(
        "src.api.ogc_api.services.generate_bim_modells.extract_psets_basepoint"
    ) as mock_psets, patch(
        "src.api.ogc_api.services.generate_bim_modells.TreesGenericApp"
    ):

        # Mock dependencies
        mock_fetcher_class.fetch_tree_data.return_value = sample_tree_data
        mock_processor.raw_data_to_dataframe.return_value = Mock(empty=False)
        mock_to_records.return_value = [{"tree": "record"}]
        mock_psets.return_value = []

        # Execute task and measure time
        start_time = time.time()
        task = execute_generate_tree_model.delay(valid_request_params.model_dump())
        result = task.get(timeout=10)
        end_time = time.time()

        execution_time = end_time - start_time

        # Verify result
        assert "model" in result

        # Verify performance (should complete within 1 second for mocked dependencies)
        assert (
            execution_time < 1.0
        ), f"Task execution took {execution_time:.2f} seconds, expected < 1.0"
