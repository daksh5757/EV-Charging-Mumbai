import pandas as pd


class RankingService:

    # MCDE weights — preserve research methodology
    WEIGHTS = {
        "predicted_ward_demand": 0.35,
        "demand_per_station": 0.25,
        "dist_to_grid_m": 0.20,
        "road_network_km": 0.20,
    }

    @staticmethod
    def min_max(
        series: pd.Series,
        invert: bool = False
    ) -> pd.Series:

        series = pd.to_numeric(
            series,
            errors="coerce"
        )

        if series.isna().any():
            raise ValueError(
                f"Invalid or missing values in ranking criterion: "
                f"{series.name}"
            )

        minimum = series.min()
        maximum = series.max()

        # Handle identical values
        if maximum == minimum:
            return pd.Series(
                0.5,
                index=series.index,
                dtype=float
            )

        norm = (
            (series - minimum) /
            (maximum - minimum)
        )

        if invert:
            return 1 - norm

        return norm

    @staticmethod
    def rank_sites(
        candidate_sites: pd.DataFrame
    ) -> pd.DataFrame:

        required_columns = list(
            RankingService.WEIGHTS.keys()
        )

        if candidate_sites.empty:
            raise ValueError(
                "No candidate sites provided for MCDE ranking."
            )

        missing = [
            col for col in required_columns
            if col not in candidate_sites.columns
        ]

        if missing:
            raise ValueError(
                f"Missing ranking columns: {missing}"
            )

        result = candidate_sites.copy()

        # Validate numeric ranking criteria
        for col in required_columns:

            result[col] = pd.to_numeric(
                result[col],
                errors="coerce"
            )

            if result[col].isna().any():
                raise ValueError(
                    f"Missing or invalid values in column: {col}"
                )

        # -----------------------------------
        # 1. NORMALIZATION
        # -----------------------------------

        norm_demand = RankingService.min_max(
            result["predicted_ward_demand"]
        )

        norm_gap = RankingService.min_max(
            result["demand_per_station"]
        )

        # Lower grid distance = better
        norm_grid = RankingService.min_max(
            result["dist_to_grid_m"],
            invert=True
        )

        norm_roads = RankingService.min_max(
            result["road_network_km"]
        )

        # -----------------------------------
        # 2. MCDE COMPOSITE SCORE
        # -----------------------------------

        result["composite_score"] = (

            RankingService.WEIGHTS[
                "predicted_ward_demand"
            ] * norm_demand

            +

            RankingService.WEIGHTS[
                "demand_per_station"
            ] * norm_gap

            +

            RankingService.WEIGHTS[
                "dist_to_grid_m"
            ] * norm_grid

            +

            RankingService.WEIGHTS[
                "road_network_km"
            ] * norm_roads

        ) * 100

        # -----------------------------------
        # 3. FINAL RANKING
        # -----------------------------------

        result = (
            result
            .sort_values(
                by="composite_score",
                ascending=False,
                kind="mergesort"
            )
            .reset_index(drop=True)
        )

        result["rank"] = result.index + 1

        return result