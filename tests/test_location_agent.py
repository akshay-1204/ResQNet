
import pytest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database.database import engine
from app.models.models import User, Shelter
from app.ai.agents.location_agent import find_nearby_shelters


def test_shelter_matching():
    # Never use the development database for this test.
    assert engine.url.database != "resqnet_test_db"

    test_engine = create_engine(
        engine.url.set(database="resqnet_test_db")
    )

    try:
        with test_engine.connect() as connection:
            database_name = connection.exec_driver_sql(
                "SELECT current_database()"
            ).scalar()

            assert database_name == "resqnet_test_db"

        # Protect all test records with an outer transaction.
        with test_engine.connect() as connection:
            transaction = connection.begin()

            try:
                with Session(
                    bind=connection,
                    join_transaction_mode="create_savepoint"
                ) as db:

                    manager = User(
                        full_name="Test Shelter Manager",
                        email="shelter-manager-test@example.com",
                        phone="9000000001",
                        hashed_password="test-only-not-for-login",
                        role="SHELTER_MANAGER",
                        is_active=True,
                    )

                    db.add(manager)
                    db.flush()

                    shelters = [
                        Shelter(
                            name="Near Shelter",
                            address="Test Near Address",
                            manager_id=manager.id,
                            total_capacity=100,
                            current_occupancy=40,
                            facilities=["WATER", "FOOD"],
                            status="ACTIVE",
                            latitude=17.390,
                            longitude=78.490,
                        ),
                        Shelter(
                            name="Far Shelter",
                            address="Test Far Address",
                            manager_id=manager.id,
                            total_capacity=80,
                            current_occupancy=20,
                            facilities=["MEDICAL"],
                            status="ACTIVE",
                            latitude=17.450,
                            longitude=78.500,
                        ),
                        Shelter(
                            name="Unknown GPS Shelter",
                            address="Test Unknown Address",
                            manager_id=manager.id,
                            total_capacity=60,
                            current_occupancy=10,
                            facilities=["FOOD"],
                            status="ACTIVE",
                        ),
                        Shelter(
                            name="Full Shelter",
                            address="Test Full Address",
                            manager_id=manager.id,
                            total_capacity=20,
                            current_occupancy=20,
                            status="ACTIVE",
                            latitude=17.386,
                            longitude=78.487,
                        ),
                        Shelter(
                            name="Inactive Shelter",
                            address="Test Inactive Address",
                            manager_id=manager.id,
                            total_capacity=100,
                            current_occupancy=0,
                            status="INACTIVE",
                            latitude=17.387,
                            longitude=78.488,
                        ),
                    ]

                    db.add_all(shelters)
                    db.flush()

                    # TEST 1: Distance-based shelter ranking.
                    results = find_nearby_shelters(
                        db=db,
                        latitude=17.385,
                        longitude=78.4867,
                    )

                    names = [s.name for s in results]

                    assert names == [
                        "Near Shelter",
                        "Far Shelter",
                        "Unknown GPS Shelter",
                    ]

                    assert results[0].distance_km is not None
                    assert results[1].distance_km is not None
                    assert results[2].distance_km is None

                    assert (
                        results[0].distance_km
                        < results[1].distance_km
                    )

                    print("GPS shelter distance ranking: PASS")

                    # TEST 2: Capacity calculation.
                    assert results[0].available_capacity == 60
                    assert results[1].available_capacity == 60
                    assert results[2].available_capacity == 50

                    print("Shelter capacity calculation: PASS")

                    # TEST 3: Full and inactive shelters excluded.
                    assert "Full Shelter" not in names
                    assert "Inactive Shelter" not in names

                    print("Full/inactive shelter filtering: PASS")

                    # TEST 4: Missing request GPS.
                    no_gps_results = find_nearby_shelters(
                        db=db,
                    )

                    assert len(no_gps_results) == 3
                    assert all(
                        shelter.distance_km is None
                        for shelter in no_gps_results
                    )

                    print("Missing GPS handling: PASS")

                    # TEST 5: Limit parameter.
                    limited_results = find_nearby_shelters(
                        db=db,
                        latitude=17.385,
                        longitude=78.4867,
                        limit=2,
                    )

                    assert len(limited_results) == 2

                    print("Shelter result limit: PASS")

                    # TEST 6: Incomplete GPS rejected.
                    with pytest.raises(ValueError):
                        find_nearby_shelters(
                            db=db,
                            latitude=17.385,
                        )

                    print("Incomplete GPS validation: PASS")

            finally:
                transaction.rollback()

    finally:
        test_engine.dispose()
