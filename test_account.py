"""Automated EcoTrack tests. Run with:  pip install pytest  then  pytest -v"""

import os
import tempfile

# Must be set BEFORE importing app, so importing never touches ecotrack.db
os.environ["ECOTRACK_DB"] = os.path.join(tempfile.mkdtemp(), "import.db")

import pytest

import database
import app as app_module


@pytest.fixture()
def client(tmp_path, monkeypatch):
    # Fresh empty database for every test
    monkeypatch.setattr(database, "DATABASE", str(tmp_path / "test.db"))
    database.init_db()
    app_module.app.config["TESTING"] = True
    return app_module.app.test_client()


def register(client, email="asha@example.com", name="Asha Rao"):
    return client.post("/api/register", json={
        "full_name": name,
        "email": email,
        "contact_number": "9999999999",
        "password": "EcoTrack123",
    })


def auth(token):
    return {"Authorization": f"Bearer {token}"}


# ---------- accounts ----------

def test_register_and_login(client):
    response = register(client)
    assert response.status_code == 201
    assert "token" in response.get_json()

    login = client.post("/api/login", json={
        "email": "asha@example.com", "password": "EcoTrack123"
    })
    assert login.status_code == 200
    assert login.get_json()["user"]["full_name"] == "Asha Rao"


def test_duplicate_email_rejected(client):
    register(client)
    assert register(client).status_code == 409


def test_short_password_rejected(client):
    response = client.post("/api/register", json={
        "full_name": "A", "email": "a@example.com",
        "contact_number": "1", "password": "short",
    })
    assert response.status_code == 400


def test_wrong_password_rejected(client):
    register(client)
    response = client.post("/api/login", json={
        "email": "asha@example.com", "password": "WrongPassword1"
    })
    assert response.status_code == 401


# ---------- authentication ----------

@pytest.mark.parametrize("path", [
    "/api/dashboard", "/api/activities", "/api/challenges",
    "/api/leaderboard", "/api/recommendations", "/api/me",
])
def test_protected_routes_need_login(client, path):
    assert client.get(path).status_code == 401


def test_bad_token_rejected(client):
    response = client.get("/api/dashboard", headers=auth("not-a-real-token"))
    assert response.status_code == 401


# ---------- activities and data isolation ----------

def test_activity_points_and_dashboard(client):
    token = register(client).get_json()["token"]

    response = client.post("/api/activities", headers=auth(token), json={
        "activity_type": "Recycling", "description": "5 bottles", "quantity": 4
    })
    assert response.status_code == 201
    assert response.get_json()["activity"]["points"] == 12

    dash = client.get("/api/dashboard", headers=auth(token)).get_json()
    assert dash["total_activities"] == 1
    assert dash["total_eco_points"] == 17  # 12 + 5 from the First Steps challenge


def test_invalid_activity_type_rejected(client):
    token = register(client).get_json()["token"]
    response = client.post("/api/activities", headers=auth(token), json={
        "activity_type": "Flying", "description": "x"
    })
    assert response.status_code == 400


def test_users_do_not_see_each_others_data(client):
    token_a = register(client, "a@example.com", "Asha Rao").get_json()["token"]
    token_b = register(client, "b@example.com", "Ben Lee").get_json()["token"]

    client.post("/api/activities", headers=auth(token_a), json={
        "activity_type": "Walking", "description": "3 km"
    })

    a_data = client.get("/api/activities", headers=auth(token_a)).get_json()
    b_data = client.get("/api/activities", headers=auth(token_b)).get_json()

    assert a_data["total_activities"] == 1
    assert b_data["total_activities"] == 0


# ---------- challenges ----------

def test_challenge_completes_automatically(client):
    token = register(client).get_json()["token"]

    response = client.post("/api/activities", headers=auth(token), json={
        "activity_type": "Recycling", "description": "x", "quantity": 2
    })
    done = response.get_json()["challenges_completed"]
    assert [c["title"] for c in done] == ["First Steps"]

    challenges = client.get("/api/challenges", headers=auth(token)).get_json()["challenges"]
    assert challenges[0]["completed"] is True
    assert challenges[1]["completed"] is False
    assert challenges[1]["progress"] == 0


def test_challenge_progress_is_per_user(client):
    token_a = register(client, "a@example.com").get_json()["token"]
    token_b = register(client, "b@example.com").get_json()["token"]

    client.post("/api/activities", headers=auth(token_a), json={
        "activity_type": "Walking", "description": "x", "quantity": 1
    })

    b_challenges = client.get("/api/challenges", headers=auth(token_b)).get_json()["challenges"]
    assert b_challenges[0]["completed"] is False


def test_quantity_scales_points_and_co2(client):
    token = register(client).get_json()["token"]

    walk = client.post("/api/activities", headers=auth(token), json={
        "activity_type": "Walking", "quantity": 10
    }).get_json()["activity"]

    assert walk["points"] == 20
    assert walk["co2_saved_kg"] == 1.7
    assert walk["description"] == "10 km"

    for bad in (100, -1, 0, "abc"):
        response = client.post("/api/activities", headers=auth(token), json={
            "activity_type": "Walking", "quantity": bad
        })
        assert response.status_code == 400


def test_edit_and_delete_activity(client):
    token_a = register(client, "a@example.com").get_json()["token"]
    token_b = register(client, "b@example.com").get_json()["token"]

    created = client.post("/api/activities", headers=auth(token_a), json={
        "activity_type": "Walking", "quantity": 2
    }).get_json()["activity"]
    url = f"/api/activities/{created['id']}"

    edited = client.put(url, headers=auth(token_a), json={"quantity": 5})
    assert edited.get_json()["activity"]["points"] == 10
    assert edited.get_json()["activity"]["description"] == "5 km"

    assert client.delete(url, headers=auth(token_b)).status_code == 404
    assert client.delete(url, headers=auth(token_a)).status_code == 200

    left = client.get("/api/activities", headers=auth(token_a)).get_json()
    assert left["total_activities"] == 0


def test_week_stats_has_seven_days(client):
    token = register(client).get_json()["token"]
    client.post("/api/activities", headers=auth(token), json={
        "activity_type": "Walking", "quantity": 5
    })

    days = client.get("/api/stats/week?tz=0", headers=auth(token)).get_json()["days"]
    assert len(days) == 7
    assert days[-1]["points"] == 10


def test_activity_types_are_public(client):
    types = client.get("/api/activity-types").get_json()["types"]
    assert {"name": "Cycling", "unit": "km", "points_per_unit": 2.5, "max": 30} in types


def test_home_serves_the_page(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"EcoTrack" in response.data


# ---------- leaderboard and profile ----------

def test_leaderboard_ranks_by_points(client):
    token_a = register(client, "a@example.com", "Asha Rao").get_json()["token"]
    token_b = register(client, "b@example.com", "Ben Lee").get_json()["token"]

    client.post("/api/activities", headers=auth(token_b), json={
        "activity_type": "Recycling", "description": "paper"
    })

    board = client.get("/api/leaderboard", headers=auth(token_a)).get_json()["leaderboard"]

    assert board[0]["name"] == "Ben L."
    assert board[0]["is_you"] is False
    assert board[1]["is_you"] is True


def test_update_profile_name(client):
    token = register(client).get_json()["token"]

    client.put("/api/me", headers=auth(token), json={"full_name": "Asha R"})
    me = client.get("/api/me", headers=auth(token)).get_json()

    assert me["user"]["full_name"] == "Asha R"


# ---------- weekly rewards ----------

def test_weekly_reward_goes_to_top_user_of_finished_week(client):
    token_a = register(client, "a@example.com", "Asha Rao").get_json()["token"]
    token_b = register(client, "b@example.com", "Ben Lee").get_json()["token"]

    # Two old activities in the same finished week (Mon 5 Jan 2026): Asha leads
    connection = database.get_connection()
    connection.execute(
        "INSERT INTO activities (user_id, activity_type, description, points, created_at) "
        "VALUES (1, 'Recycling', 'x', 10, '2026-01-05 10:00:00')"
    )
    connection.execute(
        "INSERT INTO activities (user_id, activity_type, description, points, created_at) "
        "VALUES (2, 'Walking', 'x', 8, '2026-01-06 10:00:00')"
    )
    connection.commit()
    connection.close()

    asha = client.get("/api/rewards", headers=auth(token_a)).get_json()
    ben = client.get("/api/rewards", headers=auth(token_b)).get_json()

    assert asha["total_won"] == 1
    assert ben["total_won"] == 0
    assert asha["recent_winners"][0]["name"] == "Asha R."
    assert asha["recent_winners"][0]["is_you"] is True


def test_current_week_is_not_rewarded_yet(client):
    token = register(client).get_json()["token"]

    client.post("/api/activities", headers=auth(token), json={
        "activity_type": "Recycling", "description": "bottles", "quantity": 4
    })

    rewards = client.get("/api/rewards", headers=auth(token)).get_json()
    weekly = client.get("/api/leaderboard/weekly", headers=auth(token)).get_json()

    assert rewards["total_won"] == 0
    assert weekly["leaderboard"][0]["weekly_points"] == 17  # includes challenge points
    assert weekly["leaderboard"][0]["is_you"] is True


def test_empty_week_has_no_winner(client):
    token = register(client).get_json()["token"]
    rewards = client.get("/api/rewards", headers=auth(token)).get_json()

    assert rewards["total_won"] == 0
    assert rewards["recent_winners"] == []


# ---------- daily cap and streak ----------

def insert_activity_days_ago(days_ago, user_id=1):
    when = app_module.utc_now() - app_module.timedelta(days=days_ago)
    connection = database.get_connection()
    connection.execute(
        "INSERT INTO activities (user_id, activity_type, description, points, created_at) "
        "VALUES (?, 'Walking', 'x', 8, ?)",
        (user_id, when.strftime(app_module.DB_TIME))
    )
    connection.commit()
    connection.close()


def test_daily_cap_per_activity_type(client):
    token = register(client).get_json()["token"]
    body = {"activity_type": "Recycling", "description": "bottles"}

    for _ in range(3):
        assert client.post("/api/activities", headers=auth(token), json=body).status_code == 201

    fourth = client.post("/api/activities", headers=auth(token), json=body)
    assert fourth.status_code == 400
    assert "Daily limit" in fourth.get_json()["error"]

    other = client.post("/api/activities", headers=auth(token), json={
        "activity_type": "Walking", "description": "2 km"
    })
    assert other.status_code == 201


def test_streak_counts_consecutive_days(client):
    token = register(client).get_json()["token"]

    for days_ago in (0, 1, 2):
        insert_activity_days_ago(days_ago)

    streak = client.get("/api/streak?tz=0", headers=auth(token)).get_json()

    assert streak["current_streak"] == 3
    assert streak["longest_streak"] == 3
    assert streak["logged_today"] is True
    assert streak["badges"][0]["earned"] is True
    assert streak["badges"][1]["earned"] is False


def test_streak_survives_until_end_of_today(client):
    token = register(client).get_json()["token"]

    for days_ago in (1, 2):
        insert_activity_days_ago(days_ago)

    streak = client.get("/api/streak?tz=0", headers=auth(token)).get_json()

    assert streak["current_streak"] == 2
    assert streak["logged_today"] is False


def test_streak_breaks_after_a_gap(client):
    token = register(client).get_json()["token"]

    insert_activity_days_ago(0)
    insert_activity_days_ago(3)

    streak = client.get("/api/streak?tz=0", headers=auth(token)).get_json()

    assert streak["current_streak"] == 1
    assert streak["longest_streak"] == 1


def test_streak_requires_login(client):
    assert client.get("/api/streak").status_code == 401


# ---------- activity types ----------

def test_new_activity_types_and_points(client):
    token = register(client).get_json()["token"]

    tree = client.post("/api/activities", headers=auth(token), json={
        "activity_type": "Tree Planting", "description": "neem sapling"
    })
    assert tree.status_code == 201
    assert tree.get_json()["activity"]["points"] == 25


def test_old_activity_types_no_longer_accepted(client):
    token = register(client).get_json()["token"]

    response = client.post("/api/activities", headers=auth(token), json={
        "activity_type": "Plastic Reduction", "description": "x"
    })
    assert response.status_code == 400


def test_recommendations_are_limited_to_four(client):
    token = register(client).get_json()["token"]
    recs = client.get("/api/recommendations", headers=auth(token)).get_json()
    assert recs["total_recommendations"] == 4


# ---------- repairs and stale logins ----------

def test_token_for_deleted_account_is_rejected(client):
    token = register(client).get_json()["token"]

    connection = database.get_connection()
    connection.execute("DELETE FROM users")
    connection.commit()
    connection.close()

    response = client.get("/api/challenges", headers=auth(token))
    assert response.status_code == 401


def test_broken_user_challenges_table_is_repaired(client):
    connection = database.get_connection()
    connection.execute("DROP TABLE user_challenges")
    connection.execute("ALTER TABLE challenges RENAME TO challenges_old_backup")
    connection.execute("""
        CREATE TABLE user_challenges (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            challenge_id INTEGER NOT NULL REFERENCES challenges_old_backup(id) ON DELETE CASCADE,
            completed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (user_id, challenge_id))
    """)
    connection.commit()
    connection.close()

    database.init_db()   # the repair runs here

    token = register(client).get_json()["token"]
    client.post("/api/activities", headers=auth(token), json={
        "activity_type": "Walking", "quantity": 1
    })
    response = client.get("/api/challenges", headers=auth(token))

    assert response.status_code == 200
    assert response.get_json()["challenges"][0]["completed"] is True
