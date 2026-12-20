"""allow draft snapshots before zones are complete

Revision ID: 2f3be91cd760
Revises: 065fee6399f3
Create Date: 2026-12-08

"""
from typing import Sequence, Union

from alembic import op

revision: str = "2f3be91cd760"
down_revision: Union[str, Sequence[str], None] = "065fee6399f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_disaster_zone_config_complete", "disaster_zone_configurations", type_="check")
    op.create_check_constraint(
        "ck_disaster_zone_config_coordinates_pair", "disaster_zone_configurations",
        "(latitude IS NULL AND longitude IS NULL) OR (latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180)",
    )
    op.create_check_constraint(
        "ck_disaster_zone_config_radii_order", "disaster_zone_configurations",
        "(red_radius_km IS NULL AND yellow_radius_km IS NULL AND green_radius_km IS NULL) OR (red_radius_km > 0 AND red_radius_km < yellow_radius_km AND yellow_radius_km < green_radius_km AND green_radius_km <= 500)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_disaster_zone_config_radii_order", "disaster_zone_configurations", type_="check")
    op.drop_constraint("ck_disaster_zone_config_coordinates_pair", "disaster_zone_configurations", type_="check")
    op.create_check_constraint(
        "ck_disaster_zone_config_complete", "disaster_zone_configurations",
        "(latitude IS NULL AND longitude IS NULL AND red_radius_km IS NULL AND yellow_radius_km IS NULL AND green_radius_km IS NULL) OR (latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180 AND red_radius_km > 0 AND red_radius_km < yellow_radius_km AND yellow_radius_km < green_radius_km AND green_radius_km <= 500)",
    )
