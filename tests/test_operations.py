from wardata.archive import seed
from wardata.metrics import health, sample, series


def test_probe_database(pool, local):
    from wardata.runtime import probe

    assert probe(local)["database"]


def test_gaps_and_recovery(pool):
    with pool.connection() as db:
        seed(db)
        db.execute("UPDATE jobs SET available_at=now()-interval '6 minutes'")
        db.execute("""INSERT INTO monitor.samples(bucket,metrics)
            SELECT date_trunc('hour',now()-interval '20 days')+i*interval '1 minute',
                jsonb_build_object('pending',i,'used',i*100) FROM generate_series(1,55) i""")
    sample(pool)
    sample(pool)
    with pool.connection() as db:
        warnings = [a for a in health(db)["alerts"] if a["code"] == "waiting"]
        assert len(warnings) == 1 and warnings[0]["resolved"] is None
        db.execute("UPDATE jobs SET available_at=now()")
        assert len([r for r in series(db, 720) if r["samples"] == 55]) == 1
        assert (
            db.execute("SELECT count(*) n FROM monitor.rollups WHERE peak_pending=55").fetchone()[
                "n"
            ]
            == 2
        )
    sample(pool)
    with pool.connection() as db:
        warnings = [a for a in health(db)["alerts"] if a["code"] == "waiting"]
        assert len(warnings) == 1 and warnings[0]["resolved"]


def test_repeat_rollup_at_window_edges(pool):
    from wardata.operations import maintain

    with pool.connection() as db:
        db.execute("""INSERT INTO monitor.samples(bucket,metrics)
            SELECT date_trunc('hour',now(),'UTC')-interval '2 hours'+i*interval '1 minute',
                jsonb_build_object('pending',60-i,'used',60-i) FROM generate_series(0,59) i
            UNION ALL
            SELECT date_trunc('day',now(),'UTC')-interval '2 days'+i*interval '1 hour',
                jsonb_build_object('pending',24-i,'used',24-i) FROM generate_series(0,23) i""")
        maintain(db)
        maintain(db)
        for unit, count in (("hour", 60), ("day", 24)):
            row = db.execute(
                """SELECT observations,peak_used FROM monitor.rollups WHERE unit=%s
               AND bucket=date_trunc(%s::text,now(),'UTC')-2*('1 '||%s::text)::interval""",
                (unit, unit, unit),
            ).fetchone()
            assert row == {"observations": count, "peak_used": count}


def test_stop_after_database_loss(tmp_path):
    import threading

    from wardata.local import Local
    from wardata.runtime import manager_lock, shutdown

    local = Local(tmp_path, 1)
    with manager_lock(local) as acquired:
        assert acquired
        with manager_lock(local) as other:
            assert not other
        worker = threading.Thread(target=shutdown, args=(local,))
        worker.start()
        import time

        for _ in range(50):
            if (local.home / "stop.request").exists():
                break
            time.sleep(0.02)
        assert (local.home / "stop.request").exists()
    worker.join(3)
    assert not worker.is_alive()


def test_alert_without_sample(client, local, pool):
    from conftest import login

    login(client, local)
    for _ in range(3):
        assert client.post("/v1/search", json={"extra": 1}).status_code == 422
    with pool.connection() as db:
        assert not db.execute("SELECT 1 FROM monitor.queries WHERE status='error'").fetchone()
        db.execute("UPDATE settings SET quota=1")
    assert client.get("/v1/telemetry/health").json()["critical_space"]
