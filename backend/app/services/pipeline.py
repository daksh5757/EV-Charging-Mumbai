from app.core.config import settings

from app.services.spatial_utils import SpatialService
from app.services.forecasting import ForecastingService
from app.services.demand_allocation import DemandAllocationService
from app.services.charging import ChargingService
from app.services.optimizer import PMedianOptimizer
from app.services.ranking import RankingService


class AnalysisPipeline:
    """
    Central research pipeline for Mumbai EV charging analysis.

    Research flow:

        EV registrations
              ↓
        Linear Regression Forecast
              ↓
        60:40 Ward Demand Allocation
              ↓
        Existing Charging Supply
              ↓
        Grid Proximity
              ↓
        Road Accessibility
              ↓
        Ward Distance Matrix
              ↓
        p-Median ILP
              ↓
        MCDE Ranking
              ↓
        Final Ranked Recommended Sites
    """

    # =========================================================
    # SOURCE DATA
    # =========================================================

    @staticmethod
    def load_wards():

        ward_file = (
            settings.RAW_DATA_DIR
            / "BMC_Wards (1).geojson"
        )

        if not ward_file.exists():

            ward_file = (
                settings.RAW_DATA_DIR
                / "BMC_Wards.geojson"
            )

        return SpatialService.load_wards(
            ward_file
        )

    @staticmethod
    def load_substations():

        substation_file = (
            settings.RAW_DATA_DIR
            / "mumbai_power_grid_substations_curated.csv"
        )

        return SpatialService.load_substations(
            substation_file
        )

    @staticmethod
    def load_ev_registrations():

        ev_file = (
            settings.RAW_DATA_DIR
            / "mumbai_ev_registrations_2023_2025_clean.csv"
        )

        return ForecastingService.load_registrations(
            ev_file
        )

    @staticmethod
    def load_chargers():

        charger_file = (
            settings.RAW_DATA_DIR
            / "cleaned_ev_charging_data.csv"
        )

        return ChargingService.load_charging_data(
            charger_file
        )

    # =========================================================
    # BASE DATA
    # =========================================================

    @classmethod
    def load_base_data(cls):

        wards = cls.load_wards()

        substations = cls.load_substations()

        ev_registrations = cls.load_ev_registrations()

        chargers = cls.load_chargers()

        # Ward area and centroid information
        wards = SpatialService.calculate_ward_metrics(
            wards
        )

        # Existing charging stations mapped to wards
        wards = ChargingService.add_station_counts(
            wards,
            chargers,
        )

        # Distance from ward centroid to nearest substation
        grid_distances = (
            SpatialService.calculate_grid_proximity(
                wards,
                substations,
            )
        )

        wards["dist_to_grid_m"] = grid_distances

        return {
            "wards": wards,
            "substations": substations,
            "ev_registrations": ev_registrations,
            "chargers": chargers,
        }

    # =========================================================
    # FORECAST
    # =========================================================

    @classmethod
    def run_forecast(cls):

        ev_registrations = cls.load_ev_registrations()

        predicted_city_demand = (
            ForecastingService.predict_next_month(
                ev_registrations
            )
        )

        monthly_trend = (
            ForecastingService.get_monthly_trend(
                ev_registrations
            )
        )

        return {
            "predicted_city_demand": predicted_city_demand,
            "historical_months": len(monthly_trend),
            "monthly_trend": monthly_trend,
        }

    # =========================================================
    # DEMAND ALLOCATION
    # =========================================================

    @classmethod
    def run_demand_allocation(cls):

        base_data = cls.load_base_data()

        forecast = cls.run_forecast()

        wards = DemandAllocationService.allocate_demand(
            base_data["wards"],
            forecast["predicted_city_demand"],
        )

        return {
            "wards": wards,
            "substations": base_data["substations"],
            "chargers": base_data["chargers"],
            "ev_registrations": base_data["ev_registrations"],

            "predicted_city_demand": (
                forecast["predicted_city_demand"]
            ),

            "historical_months": (
                forecast["historical_months"]
            ),

            "monthly_trend": forecast["monthly_trend"],
        }

    # =========================================================
    # P-MEDIAN OPTIMIZATION + MCDE RANKING
    # =========================================================

    @classmethod
    def run_p_median(cls):
        """
        Execute the complete location optimization workflow.

        Stage 1:
            p-Median selects exactly eight candidate wards.

        Stage 2:
            MCDE ranks the selected candidate wards.

        The original p-Median objective and constraints
        remain unchanged.
        """

        # -----------------------------------------------------
        # STEP 1: Demand allocation
        # -----------------------------------------------------

        demand_data = cls.run_demand_allocation()

        wards = demand_data["wards"]

        # -----------------------------------------------------
        # STEP 2: Validate MCDE input features
        # -----------------------------------------------------

        required_ranking_columns = [
            "predicted_ward_demand",
            "demand_per_station",
            "dist_to_grid_m",
            "road_network_km",
        ]

        missing_columns = [
            col
            for col in required_ranking_columns
            if col not in wards.columns
        ]

        if missing_columns:
            raise ValueError(
                "Missing MCDE ranking features: "
                f"{missing_columns}"
            )

        # -----------------------------------------------------
        # STEP 3: Generate ward distance matrix
        # -----------------------------------------------------

        distance_matrix = (
            SpatialService.generate_distance_matrix(
                wards
            )
        )

        # -----------------------------------------------------
        # STEP 4: Run p-Median optimization
        # -----------------------------------------------------

        selected_sites, solver_status = (
            PMedianOptimizer.optimize(
                wards=wards,
                distance_matrix=distance_matrix,
                p=settings.P_MEDIAN_SITES,
                alpha=settings.GRID_PENALTY_ALPHA,
            )
        )

        # -----------------------------------------------------
        # STEP 5: Validate selected sites
        # -----------------------------------------------------

        if selected_sites.empty:
            raise RuntimeError(
                "p-Median returned no selected sites."
            )

        if len(selected_sites) != settings.P_MEDIAN_SITES:
            raise RuntimeError(
                f"Expected {settings.P_MEDIAN_SITES} "
                f"selected sites, but received "
                f"{len(selected_sites)}."
            )

        # -----------------------------------------------------
        # STEP 6: MCDE RANKING
        # -----------------------------------------------------

        ranked_sites = RankingService.rank_sites(
            selected_sites
        )

        # -----------------------------------------------------
        # STEP 7: Return complete analysis results
        # -----------------------------------------------------

        return {
            "wards": wards,

            "substations": demand_data[
                "substations"
            ],

            "chargers": demand_data[
                "chargers"
            ],

            "ev_registrations": demand_data[
                "ev_registrations"
            ],

            "monthly_trend": demand_data[
                "monthly_trend"
            ],

            "predicted_city_demand": demand_data[
                "predicted_city_demand"
            ],

            "historical_months": demand_data[
                "historical_months"
            ],

            "distance_matrix": distance_matrix,

            # Original p-Median output
            "selected_sites": selected_sites,

            # MCDE-ranked output
            "ranked_sites": ranked_sites,

            "solver_status": solver_status,
        }