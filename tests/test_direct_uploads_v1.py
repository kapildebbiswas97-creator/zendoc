import json
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Event

import pytest

from tests.test_milestone1 import api_token, csrf, make_app, register_web, login_web
from zendoc import direct_uploads
from zendoc.db import get_db, now_iso


class FakeBlobStore:
    body = b""
    deleted = []

    def __init__(self, prefix):
        self.prefix = prefix

    def key(self, value):
        assert value.startswith(self.prefix)
        return value

    def _client(self):
        return self

    def head_blob(self, pathname):
        return SimpleNamespace(size=len(self.body), content_type="application/pdf")

    def read(self, pathname, max_bytes):
        assert len(self.body) <= max_bytes
        return self.body, "application/pdf"

    def delete(self, pathname):
        self.deleted.append(pathname)

    def status(self):
        return {"status": "configured_unverified"}


def configured_app(tmp_path):
    app = make_app(tmp_path)
    app.config.update(
        DIRECT_UPLOADS_ENABLED=True,
        STORAGE_PROVIDER="vercel_blob",
        SECRET_KEY="test-direct-upload-secret-key-0123456789",
    )
    return app


def create_intent(app, *, purpose="medical_record", filename="report.pdf", mime="application/pdf", size=16, owner=7):
    return direct_uploads.create_upload_intent(owner, purpose, filename, mime, size)


@pytest.mark.parametrize(
    "purpose,filename,mime,limit",
    [
        ("medical_record", "report.pdf", "application/pdf", 10 * 1024 * 1024),
        ("community_post", "photo.png", "image/png", 25 * 1024 * 1024),
    ],
)
@pytest.mark.parametrize("offset,accepted", [(-1, True), (0, True), (1, False)])
def test_intent_enforces_each_upload_size_boundary(tmp_path, purpose, filename, mime, limit, offset, accepted):
    app = configured_app(tmp_path)
    with app.app_context():
        if accepted:
            intent = create_intent(app, purpose=purpose, filename=filename, mime=mime, size=limit + offset)
            assert intent["maximum_size_bytes"] == limit
            assert intent["pathname"].startswith("medical-records/" if purpose == "medical_record" else "community-media/")
        else:
            with pytest.raises(ValueError, match="between 1 byte"):
                create_intent(app, purpose=purpose, filename=filename, mime=mime, size=limit + offset)


@pytest.mark.parametrize(
    "filename,mime,purpose",
    [
        ("image.pdf", "image/png", "medical_record"),
        ("photo.jpg", "video/mp4", "community_post"),
        ("unsupported.exe", "application/octet-stream", "message_media"),
    ],
)
def test_intent_rejects_disallowed_mime_and_extension_pairs(tmp_path, filename, mime, purpose):
    app = configured_app(tmp_path)
    with app.app_context(), pytest.raises(ValueError, match="extension and type"):
        create_intent(app, purpose=purpose, filename=filename, mime=mime)


def test_valid_medical_upload_is_verified_and_replay_is_rejected(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    FakeBlobStore.body = b"%PDF-1.7\nvalid test payload"
    FakeBlobStore.deleted = []
    monkeypatch.setattr(direct_uploads, "VercelBlobStore", FakeBlobStore)
    with app.app_context():
        intent = create_intent(app, size=len(FakeBlobStore.body))
        payload = direct_uploads.inspect_ticket(intent["upload_ticket"])
        assert payload["path"] == intent["pathname"]
        row, (upload, stored) = direct_uploads.consume_uploaded_intent(intent["intent_id"], 7, "medical_record")
        assert upload.filename == "report.pdf"
        assert stored is None
        direct_uploads.complete_uploaded_intent(intent["intent_id"])
        with pytest.raises(ValueError, match="no longer valid"):
            direct_uploads.inspect_ticket(intent["upload_ticket"])
        with pytest.raises(ValueError, match="already used"):
            direct_uploads.consume_uploaded_intent(intent["intent_id"], 7, "medical_record")
        with pytest.raises(ValueError, match="already finalized"):
            direct_uploads.complete_uploaded_intent(intent["intent_id"])
        assert row["status"] == "processing"


def test_lazy_upload_intent_schema_migration_is_additive_for_existing_rows(tmp_path):
    app = configured_app(tmp_path)
    with app.app_context():
        db = get_db()
        db.execute(
            """CREATE TABLE direct_upload_intents (
                id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL, purpose TEXT NOT NULL,
                pathname TEXT NOT NULL UNIQUE, original_filename TEXT NOT NULL, mime_type TEXT NOT NULL,
                expected_size_bytes INTEGER NOT NULL, maximum_size_bytes INTEGER NOT NULL,
                target_id INTEGER, conversation_id INTEGER, status TEXT NOT NULL DEFAULT 'pending',
                expires_at TEXT NOT NULL, created_at TEXT NOT NULL, completed_at TEXT
            )"""
        )
        db.execute(
            """INSERT INTO direct_upload_intents
               (id,owner_id,purpose,pathname,original_filename,mime_type,expected_size_bytes,
                maximum_size_bytes,status,expires_at,created_at)
               VALUES ('a',7,'medical_record','medical-records/a.pdf','a.pdf','application/pdf',1,10485760,
                       'processing','2000-01-01T00:00:00+00:00','1999-01-01T00:00:00+00:00')"""
        )
        db.commit()
        direct_uploads.ensure_upload_intent_schema()
        row = db.execute("SELECT * FROM direct_upload_intents WHERE id='a'").fetchone()
        columns = {item["name"] for item in db.execute("PRAGMA table_info(direct_upload_intents)").fetchall()}
        assert row["owner_id"] == 7
        assert row["processing_lease_until"] == row["expires_at"]
        assert {"cleanup_attempts", "cleanup_next_attempt_at", "cleanup_lease_until"} <= columns


def test_schema_backfills_null_processing_lease_even_when_column_exists(tmp_path):
    app = configured_app(tmp_path)
    with app.app_context():
        direct_uploads.ensure_upload_intent_schema()
        db = get_db()
        db.execute(
            """INSERT INTO direct_upload_intents
               (id,owner_id,purpose,pathname,original_filename,mime_type,expected_size_bytes,
                maximum_size_bytes,status,expires_at,created_at,processing_lease_until)
               VALUES (?,?,?,?,?,?,?,?,'processing',?,?,NULL)""",
            (
                "b" * 32, 7, "medical_record", "medical-records/b.pdf", "b.pdf", "application/pdf",
                1, 10 * 1024 * 1024, "2000-01-01T00:00:00+00:00", "1999-01-01T00:00:00+00:00",
            ),
        )
        db.commit()
        app.extensions.pop("zendoc_direct_upload_schema_ready", None)
        direct_uploads.ensure_upload_intent_schema()
        row = db.execute("SELECT * FROM direct_upload_intents WHERE id=?", ("b" * 32,)).fetchone()
        assert row["processing_lease_until"] == row["expires_at"]


def test_missing_object_verification_defers_cleanup_until_after_expiry(tmp_path, monkeypatch):
    app = configured_app(tmp_path)

    class MissingBlobError(Exception):
        status_code = 404

    def missing_object(_row):
        raise MissingBlobError("object not found")

    actions = []
    monkeypatch.setattr(direct_uploads, "verify_uploaded_object", missing_object)
    monkeypatch.setattr(
        direct_uploads, "delete_uploaded_object",
        lambda row: actions.append(("object", row["pathname"])) or True,
    )
    monkeypatch.setattr(
        direct_uploads, "delete_upload_lock",
        lambda row: actions.append(("lock", row["id"])) or True,
    )
    with app.app_context():
        intent = create_intent(app)
        with pytest.raises(MissingBlobError):
            direct_uploads.consume_uploaded_intent(intent["intent_id"], 7, "medical_record")
        row = direct_uploads.get_upload_intent(intent["intent_id"])
        assert row["status"] == "cleanup_pending"
        assert row["cleanup_final_status"] == "failed"
        assert row["cleanup_next_attempt_at"] > row["expires_at"]
        assert actions == []
        get_db().execute(
            "UPDATE direct_upload_intents SET expires_at=?,cleanup_next_attempt_at=? WHERE id=?",
            ("2000-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00", intent["intent_id"]),
        )
        get_db().commit()
        assert direct_uploads.cleanup_expired_upload_intents() == 1
        assert direct_uploads.get_upload_intent(intent["intent_id"])["status"] == "failed"
        assert actions == [("object", intent["pathname"]), ("lock", intent["intent_id"])]


def test_reference_check_ignores_unpublished_content_and_deleted_messages(tmp_path):
    app = configured_app(tmp_path)
    client = app.test_client()
    register_web(client, "patient", "reference-check@example.com")
    with app.app_context():
        from zendoc.health_social import ensure_health_social_schema

        ensure_health_social_schema()
        db = get_db()
        user_id = db.execute(
            "SELECT id FROM users WHERE email=?", ("reference-check@example.com",)
        ).fetchone()["id"]
        now = now_iso()
        post_path = f"community-media/{'a' * 32}.png"
        story_path = f"community-media/{'b' * 32}.png"
        message_path = f"community-media/{'c' * 32}.png"
        db.execute(
            """INSERT INTO health_social_posts
               (author_id,lane,body,media_storage_key,moderation_status,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?)""",
            (user_id, "general", "removed post", post_path, "deleted_by_author", now, now),
        )
        db.execute(
            """INSERT INTO health_social_stories
               (author_id,lane,body,media_storage_key,moderation_status,created_at,expires_at)
               VALUES (?,?,?,?,?,?,?)""",
            (user_id, "general", "removed story", story_path, "removed", now, "2099-01-01T00:00:00+00:00"),
        )
        conversation_id = db.execute(
            """INSERT INTO conversations (conversation_type,created_by,created_at,updated_at)
               VALUES ('direct',?,?,?)""",
            (user_id, now, now),
        ).lastrowid
        message_id = db.execute(
            "INSERT INTO messages (conversation_id,sender_id,body,created_at) VALUES (?,?,?,?)",
            (conversation_id, user_id, "deleted message", now),
        ).lastrowid
        db.execute(
            """INSERT INTO message_attachments (message_id,attachment_type,metadata_json,created_at)
               VALUES (?,?,?,?)""",
            (message_id, "media", json.dumps({"storage_key": message_path}), now),
        )
        db.commit()
        assert direct_uploads._intent_object_is_referenced(
            {"purpose": "community_post", "pathname": post_path}
        ) is False
        assert direct_uploads._intent_object_is_referenced(
            {"purpose": "community_story", "pathname": story_path}
        ) is False
        assert direct_uploads._intent_object_is_referenced(
            {"purpose": "message_media", "pathname": message_path}
        ) is True
        db.execute(
            "UPDATE health_social_posts SET moderation_status='published' WHERE media_storage_key=?",
            (post_path,),
        )
        db.execute(
            "UPDATE health_social_stories SET moderation_status='published' WHERE media_storage_key=?",
            (story_path,),
        )
        db.execute("UPDATE messages SET deleted_at=? WHERE id=?", (now, message_id))
        db.commit()
        assert direct_uploads._intent_object_is_referenced(
            {"purpose": "community_post", "pathname": post_path}
        ) is True
        assert direct_uploads._intent_object_is_referenced(
            {"purpose": "community_story", "pathname": story_path}
        ) is True
        assert direct_uploads._intent_object_is_referenced(
            {"purpose": "message_media", "pathname": message_path}
        ) is False
        db.execute("UPDATE messages SET deleted_at=NULL WHERE id=?", (message_id,))
        db.commit()
        assert direct_uploads._intent_object_is_referenced(
            {"purpose": "message_media", "pathname": message_path}
        ) is True


def test_direct_upload_cleanup_cron_is_authenticated_and_bounded(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    import zendoc.routes as routes

    calls = []
    monkeypatch.setattr(routes, "cleanup_expired_upload_intents", lambda *, limit: calls.append(limit) or 4)
    monkeypatch.delenv("CRON_SECRET", raising=False)
    client = app.test_client()
    assert client.get("/internal/cron/direct-upload-cleanup").status_code == 503
    monkeypatch.setenv("CRON_SECRET", "test-cron-secret-value")
    assert client.get("/internal/cron/direct-upload-cleanup").status_code == 401
    response = client.get(
        "/internal/cron/direct-upload-cleanup",
        headers={"Authorization": "Bearer test-cron-secret-value"},
    )
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok", "processed": 4}
    assert calls == [100]


def test_community_upload_is_verified_with_media_kind_and_private_path(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    FakeBlobStore.body = b"\x89PNG\r\n\x1a\n" + (b"\x00" * 40)
    FakeBlobStore.deleted = []
    monkeypatch.setattr(direct_uploads, "VercelBlobStore", FakeBlobStore)
    with app.app_context():
        intent = create_intent(
            app, purpose="community_post", filename="photo.png", mime="image/png", size=len(FakeBlobStore.body)
        )
        _row, (_upload, stored) = direct_uploads.consume_uploaded_intent(intent["intent_id"], 7, "community_post")
        assert stored.storage_key == intent["pathname"]
        assert stored.media_kind == "image"
        assert stored.size_bytes == len(FakeBlobStore.body)


@pytest.mark.parametrize(
    "purpose,filename,mime,size",
    [
        ("medical_record", "near-limit.pdf", "application/pdf", 10 * 1024 * 1024 - 1),
        ("medical_record", "limit.pdf", "application/pdf", 10 * 1024 * 1024),
        ("community_post", "near-limit.png", "image/png", 25 * 1024 * 1024 - 1),
        ("community_post", "limit.png", "image/png", 25 * 1024 * 1024),
    ],
)
def test_verified_blob_content_succeeds_below_and_at_each_size_limit(tmp_path, monkeypatch, purpose, filename, mime, size):
    app = configured_app(tmp_path)
    signature = b"%PDF-1.7\n" if purpose == "medical_record" else b"\x89PNG\r\n\x1a\n"
    FakeBlobStore.body = signature + (b"x" * (size - len(signature)))
    FakeBlobStore.deleted = []
    monkeypatch.setattr(direct_uploads, "VercelBlobStore", FakeBlobStore)
    try:
        with app.app_context():
            intent = create_intent(app, purpose=purpose, filename=filename, mime=mime, size=size)
            _row, (_upload, media) = direct_uploads.consume_uploaded_intent(intent["intent_id"], 7, purpose)
            if purpose == "medical_record":
                assert media is None
            else:
                assert media.size_bytes == size
    finally:
        FakeBlobStore.body = b""


def test_expired_authorization_and_cross_account_intent_are_rejected(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    with app.app_context():
        intent = create_intent(app)
        with pytest.raises(PermissionError, match="another account"):
            direct_uploads.consume_uploaded_intent(intent["intent_id"], 8, "medical_record")

        current_time = direct_uploads.time.time()
        monkeypatch.setattr(direct_uploads.time, "time", lambda: current_time + direct_uploads.DIRECT_UPLOAD_INTENT_TTL_SECONDS + 1)
        with pytest.raises(ValueError, match="expired"):
            direct_uploads.inspect_ticket(intent["upload_ticket"])


def test_wrong_purpose_and_invalid_signature_are_rejected(tmp_path):
    app = configured_app(tmp_path)
    with app.app_context():
        intent = create_intent(app)
        with pytest.raises(ValueError, match="different upload type"):
            direct_uploads.consume_uploaded_intent(intent["intent_id"], 7, "community_post")
        with pytest.raises(ValueError, match="invalid"):
            direct_uploads.inspect_ticket(intent["upload_ticket"] + "tampered")


def test_two_concurrent_consumers_can_claim_only_one_intent(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    FakeBlobStore.body = b"%PDF-1.7\nconcurrent consumer"
    monkeypatch.setattr(direct_uploads, "VercelBlobStore", FakeBlobStore)
    with app.app_context():
        intent = create_intent(app, size=len(FakeBlobStore.body))

    def consume():
        with app.app_context():
            try:
                direct_uploads.consume_uploaded_intent(intent["intent_id"], 7, "medical_record")
                return "claimed"
            except ValueError:
                return "rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _index: consume(), range(2)))
    assert sorted(results) == ["claimed", "rejected"]
    with app.app_context():
        assert direct_uploads.get_upload_intent(intent["intent_id"])["status"] == "processing"
        direct_uploads.complete_uploaded_intent(intent["intent_id"])
        with pytest.raises(ValueError, match="already used"):
            direct_uploads.consume_uploaded_intent(intent["intent_id"], 7, "medical_record")


def test_uploaded_content_validation_failure_deletes_blob_and_consumes_intent(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    FakeBlobStore.body = b"not a PDF"
    FakeBlobStore.deleted = []
    monkeypatch.setattr(direct_uploads, "VercelBlobStore", FakeBlobStore)
    with app.app_context():
        intent = create_intent(app, size=len(FakeBlobStore.body))
        with pytest.raises(ValueError, match="content does not match"):
            direct_uploads.consume_uploaded_intent(intent["intent_id"], 7, "medical_record")
        row = direct_uploads.get_upload_intent(intent["intent_id"])
        assert row["status"] == "cleanup_pending"
        assert row["cleanup_final_status"] == "failed"
        assert row["cleanup_object_done"] == 1
        assert row["cleanup_lock_done"] == 0
        assert FakeBlobStore.deleted == [intent["pathname"]]


def test_expired_unfinished_upload_is_cleaned_before_new_intent(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    FakeBlobStore.deleted = []
    monkeypatch.setattr(direct_uploads, "VercelBlobStore", FakeBlobStore)
    with app.app_context():
        intent = create_intent(app)
        get_db().execute(
            "UPDATE direct_upload_intents SET expires_at=? WHERE id=?",
            ("2000-01-01T00:00:00+00:00", intent["intent_id"]),
        )
        get_db().commit()
        assert direct_uploads.cleanup_expired_upload_intents() == 1
        assert direct_uploads.get_upload_intent(intent["intent_id"])["status"] == "expired"
        assert FakeBlobStore.deleted == [
            intent["pathname"],
            f"zendoc-upload-locks/{intent['intent_id']}.lock",
        ]


def test_failed_blob_delete_is_persisted_and_retry_eventually_succeeds(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    FakeBlobStore.deleted = []
    failed = {"path": None}

    class FailOnceBlobStore(FakeBlobStore):
        def delete(self, pathname):
            if pathname == failed["path"]:
                failed["path"] = None
                raise RuntimeError("temporary Blob delete failure")
            super().delete(pathname)

    monkeypatch.setattr(direct_uploads, "VercelBlobStore", FailOnceBlobStore)
    with app.app_context():
        intent = create_intent(app)
        failed["path"] = intent["pathname"]
        get_db().execute(
            "UPDATE direct_upload_intents SET expires_at=? WHERE id=?",
            ("2000-01-01T00:00:00+00:00", intent["intent_id"]),
        )
        get_db().commit()
        assert direct_uploads.cleanup_expired_upload_intents() == 1
        row = direct_uploads.get_upload_intent(intent["intent_id"])
        assert row["status"] == "cleanup_pending"
        assert row["cleanup_attempts"] == 1
        assert row["cleanup_next_attempt_at"] > now_iso()
        # A failed object deletion must leave the one-use lock in place.
        assert FakeBlobStore.deleted == []

        get_db().execute(
            "UPDATE direct_upload_intents SET cleanup_next_attempt_at=? WHERE id=?",
            ("2000-01-01T00:00:00+00:00", intent["intent_id"]),
        )
        get_db().commit()
        assert direct_uploads.cleanup_expired_upload_intents() == 1
        assert direct_uploads.get_upload_intent(intent["intent_id"])["status"] == "expired"
        assert intent["pathname"] in FakeBlobStore.deleted
        assert f"zendoc-upload-locks/{intent['intent_id']}.lock" in FakeBlobStore.deleted
        deleted_count = len(FakeBlobStore.deleted)
        assert direct_uploads.cleanup_expired_upload_intents() == 0
        assert len(FakeBlobStore.deleted) == deleted_count


def test_persisted_metadata_prevents_object_deletion_but_cleans_expired_lock(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    FakeBlobStore.deleted = []
    monkeypatch.setattr(direct_uploads, "VercelBlobStore", FakeBlobStore)
    monkeypatch.setattr(direct_uploads, "_intent_object_is_referenced", lambda _row: True)
    with app.app_context():
        intent = create_intent(app)
        get_db().execute(
            "UPDATE direct_upload_intents SET expires_at=? WHERE id=?",
            ("2000-01-01T00:00:00+00:00", intent["intent_id"]),
        )
        get_db().commit()
        assert direct_uploads.cleanup_expired_upload_intents() == 1
        assert direct_uploads.get_upload_intent(intent["intent_id"])["status"] == "completed"
        assert intent["pathname"] not in FakeBlobStore.deleted
        assert FakeBlobStore.deleted == [f"zendoc-upload-locks/{intent['intent_id']}.lock"]


def test_active_processing_intent_is_not_cleaned_before_lease_expires(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    FakeBlobStore.deleted = []
    monkeypatch.setattr(direct_uploads, "VercelBlobStore", FakeBlobStore)
    with app.app_context():
        intent = create_intent(app)
        get_db().execute(
            """UPDATE direct_upload_intents SET status='processing',expires_at=?,processing_lease_until=?
               WHERE id=?""",
            ("2000-01-01T00:00:00+00:00", "2099-01-01T00:00:00+00:00", intent["intent_id"]),
        )
        get_db().commit()
        assert direct_uploads.cleanup_expired_upload_intents() == 0
        assert direct_uploads.get_upload_intent(intent["intent_id"])["status"] == "processing"
        assert FakeBlobStore.deleted == []


def test_cleanup_cannot_race_with_successful_active_finalization(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    FakeBlobStore.body = b"%PDF-1.7\nlease protected finalization"
    FakeBlobStore.deleted = []
    monkeypatch.setattr(direct_uploads, "VercelBlobStore", FakeBlobStore)
    verification_started = Event()
    release_verification = Event()

    def slow_verification(_row):
        verification_started.set()
        assert release_verification.wait(timeout=30)
        return None, None

    monkeypatch.setattr(direct_uploads, "verify_uploaded_object", slow_verification)
    with app.app_context():
        intent = create_intent(app, size=len(FakeBlobStore.body))

    def finalize():
        with app.app_context():
            direct_uploads.consume_uploaded_intent(intent["intent_id"], 7, "medical_record")
            direct_uploads.complete_uploaded_intent(intent["intent_id"])
            return direct_uploads.get_upload_intent(intent["intent_id"])["status"]

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(finalize)
        assert verification_started.wait(timeout=30)
        with app.app_context():
            active = direct_uploads.get_upload_intent(intent["intent_id"])
            assert active["status"] == "processing"
            assert active["processing_lease_until"] > now_iso()
            get_db().execute(
                "UPDATE direct_upload_intents SET expires_at=? WHERE id=?",
                ("2000-01-01T00:00:00+00:00", intent["intent_id"]),
            )
            get_db().commit()
            assert direct_uploads.cleanup_expired_upload_intents() == 0
            assert direct_uploads.get_upload_intent(intent["intent_id"])["status"] == "processing"
        release_verification.set()
        assert future.result(timeout=30) == "completed"

    with app.app_context():
        assert direct_uploads.cleanup_expired_upload_intents() == 1
        assert direct_uploads.get_upload_intent(intent["intent_id"])["status"] == "completed"
        assert intent["pathname"] not in FakeBlobStore.deleted
        assert FakeBlobStore.deleted == [f"zendoc-upload-locks/{intent['intent_id']}.lock"]


def test_abandoned_processing_lease_expires_and_cleanup_is_bounded(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    FakeBlobStore.deleted = []

    class FailingBlobStore(FakeBlobStore):
        def delete(self, pathname):
            raise RuntimeError("persistent test deletion failure")

    monkeypatch.setattr(direct_uploads, "VercelBlobStore", FailingBlobStore)
    with app.app_context():
        intent = create_intent(app)
        get_db().execute(
            """UPDATE direct_upload_intents SET status='processing',expires_at=?,processing_lease_until=?
               WHERE id=?""",
            ("2000-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00", intent["intent_id"]),
        )
        get_db().commit()
        for expected_attempt, delay in enumerate(direct_uploads.CLEANUP_BACKOFF_SECONDS, start=1):
            assert direct_uploads.cleanup_expired_upload_intents(limit=1) == 1
            row = direct_uploads.get_upload_intent(intent["intent_id"])
            assert row["status"] == "cleanup_pending"
            assert row["cleanup_attempts"] == expected_attempt
            next_at = datetime.fromisoformat(row["cleanup_next_attempt_at"])
            prior = datetime.now(timezone.utc)
            assert 0 < (next_at - prior).total_seconds() <= delay + 2
            get_db().execute(
                "UPDATE direct_upload_intents SET cleanup_next_attempt_at=? WHERE id=?",
                ("2000-01-01T00:00:00+00:00", intent["intent_id"]),
            )
            get_db().commit()
        attempts = int(direct_uploads.get_upload_intent(intent["intent_id"])["cleanup_attempts"])
        assert direct_uploads.cleanup_expired_upload_intents(limit=1) == 1
        assert int(direct_uploads.get_upload_intent(intent["intent_id"])["cleanup_attempts"]) == attempts + 1
        assert len(FakeBlobStore.deleted) == 0


def test_failed_response_cleanup_preserves_blob_already_referenced_by_metadata(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    deleted = []
    monkeypatch.setattr(direct_uploads, "_intent_object_is_referenced", lambda _row: True)
    monkeypatch.setattr(direct_uploads, "delete_uploaded_object", lambda row: deleted.append(row["pathname"]))
    with app.app_context():
        intent = create_intent(app)
        get_db().execute(
            "UPDATE direct_upload_intents SET status='processing',processing_lease_until=? WHERE id=?",
            ("2099-01-01T00:00:00+00:00", intent["intent_id"]),
        )
        get_db().commit()
        row = direct_uploads.get_upload_intent(intent["intent_id"])
        direct_uploads.fail_uploaded_intent(intent["intent_id"], row)
        assert direct_uploads.get_upload_intent(intent["intent_id"])["status"] == "completed"
        assert deleted == []


def test_unauthenticated_user_cannot_request_upload_authorization(tmp_path):
    app = configured_app(tmp_path)
    response = app.test_client().post(
        "/api/v1/upload-intents",
        json={"purpose": "medical_record", "filename": "report.pdf", "mime_type": "application/pdf", "size_bytes": 8},
    )
    assert response.status_code == 401


def test_authenticated_upload_authorization_requires_csrf_and_persists_intent(tmp_path):
    app = configured_app(tmp_path)
    client = app.test_client()
    register_web(client, "patient", "intent-owner@example.com")
    login_web(client, "patient", "intent-owner@example.com")
    page = client.get("/records")
    token = csrf(page.get_data(as_text=True))
    response = client.post(
        "/api/v1/upload-intents",
        json={
            "csrf_token": token,
            "purpose": "medical_record",
            "filename": "report.pdf",
            "mime_type": "application/pdf",
            "size_bytes": 12,
        },
    )
    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    body = response.get_json()
    assert body["pathname"].startswith("medical-records/")
    assert body["maximum_size_bytes"] == 10 * 1024 * 1024
    with app.app_context():
        payload = direct_uploads.inspect_ticket(body["upload_ticket"])
        assert payload["id"] == body["intent_id"]
        assert payload["owner"] == get_db().execute(
            "SELECT id FROM users WHERE email=?", ("intent-owner@example.com",)
        ).fetchone()["id"]
    rejected = client.post(
        "/api/v1/upload-intents",
        json={"csrf_token": "invalid", "purpose": "medical_record", "filename": "report.pdf", "mime_type": "application/pdf", "size_bytes": 12},
    )
    assert rejected.status_code == 400
    malformed = client.post("/api/v1/upload-intents", json=["not", "an", "object"])
    assert malformed.status_code == 400


def test_upload_intent_for_unknown_patient_returns_not_found(tmp_path):
    app = configured_app(tmp_path)
    client = app.test_client()
    token = api_token(client, "unknown-patient-intent@example.com")
    response = client.post(
        "/api/v1/upload-intents",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "purpose": "medical_record",
            "patient_id": 999999,
            "filename": "report.pdf",
            "mime_type": "application/pdf",
            "size_bytes": 8,
        },
    )
    assert response.status_code == 404


def test_web_record_finalization_rechecks_patient_authorization(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    owner = app.test_client()
    other = app.test_client()
    register_web(owner, "patient", "web-intent-owner@example.com")
    register_web(other, "patient", "web-intent-other@example.com")
    login_web(owner, "patient", "web-intent-owner@example.com")
    FakeBlobStore.body = b"%PDF-1.7\ncross-patient direct upload"
    FakeBlobStore.deleted = []
    monkeypatch.setattr(direct_uploads, "VercelBlobStore", FakeBlobStore)
    with app.app_context():
        db = get_db()
        owner_id = db.execute(
            "SELECT id FROM users WHERE email=?", ("web-intent-owner@example.com",)
        ).fetchone()["id"]
        other_id = db.execute(
            "SELECT id FROM users WHERE email=?", ("web-intent-other@example.com",)
        ).fetchone()["id"]
        intent = direct_uploads.create_upload_intent(
            owner_id,
            "medical_record",
            "report.pdf",
            "application/pdf",
            len(FakeBlobStore.body),
            target_id=other_id,
        )
    page = owner.get("/records")
    token = csrf(page.get_data(as_text=True))
    response = owner.post(
        "/records",
        data={
            "csrf_token": token,
            "upload_intent_id": intent["intent_id"],
            "title": "Cross-patient report",
            "category": "Medical report",
            "report_type": "blood_test",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) AS c FROM medical_records").fetchone()["c"] == 0
        row = direct_uploads.get_upload_intent(intent["intent_id"])
        assert row["status"] == "cleanup_pending"
        assert row["cleanup_object_done"] == 1
        assert FakeBlobStore.deleted == [intent["pathname"]]


def test_private_record_download_still_rejects_a_different_account(tmp_path):
    app = configured_app(tmp_path)
    owner = app.test_client()
    other = app.test_client()
    register_web(owner, "patient", "upload-owner@example.com")
    register_web(other, "patient", "upload-other@example.com")
    login_web(owner, "patient", "upload-owner@example.com")
    login_web(other, "patient", "upload-other@example.com")
    with app.app_context():
        owner_id = get_db().execute("SELECT id FROM users WHERE email=?", ("upload-owner@example.com",)).fetchone()["id"]
        cursor = get_db().execute(
            """INSERT INTO medical_records
               (owner_id,uploaded_by,title,category,original_filename,stored_filename,mime_type,file_size,created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (owner_id, owner_id, "Private", "Medical report", "private.pdf", "medical-records/private.pdf", "application/pdf", 8, now_iso()),
        )
        get_db().commit()
        record_id = cursor.lastrowid
    response = other.get(f"/records/{record_id}/download")
    assert response.status_code == 403


def test_direct_community_media_delete_removes_private_blob(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    client = app.test_client()
    FakeBlobStore.body = b"\x89PNG\r\n\x1a\n" + (b"\x00" * 40)
    FakeBlobStore.deleted = []
    monkeypatch.setattr(direct_uploads, "VercelBlobStore", FakeBlobStore)
    from zendoc import community_media

    monkeypatch.setattr(community_media, "VercelBlobStore", FakeBlobStore)
    register_web(client, "patient", "community-upload@example.com")
    login_web(client, "patient", "community-upload@example.com")
    page = client.get("/community")
    token = csrf(page.get_data(as_text=True))
    intent_response = client.post(
        "/api/v1/upload-intents",
        json={
            "csrf_token": token,
            "purpose": "community_post",
            "filename": "photo.png",
            "mime_type": "image/png",
            "size_bytes": len(FakeBlobStore.body),
        },
    )
    assert intent_response.status_code == 201
    intent = intent_response.get_json()
    from zendoc.health_social import lane_catalog

    published = client.post(
        "/community",
        data={
            "csrf_token": token,
            "action": "post",
            "accept_guidelines": "1",
            "lane": lane_catalog()[0]["id"],
            "body": "Direct upload test post",
            "upload_intent_id": intent["intent_id"],
        },
        follow_redirects=True,
    )
    assert published.status_code == 200
    with app.app_context():
        row = get_db().execute(
            "SELECT id,media_storage_key FROM health_social_posts WHERE body=?",
            ("Direct upload test post",),
        ).fetchone()
        assert row and row["media_storage_key"] == intent["pathname"]
        assert direct_uploads.get_upload_intent(intent["intent_id"])["status"] == "completed"
        post_id = int(row["id"])
    deleted = client.post(
        "/community",
        data={"csrf_token": token, "action": "delete_post", "post_id": str(post_id)},
        follow_redirects=True,
    )
    assert deleted.status_code == 200
    assert FakeBlobStore.deleted == [intent["pathname"]]


def test_medical_report_form_completes_direct_upload_and_keeps_private_download(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    client = app.test_client()
    FakeBlobStore.body = b"%PDF-1.7\nDirect upload report"
    FakeBlobStore.deleted = []
    monkeypatch.setattr(direct_uploads, "VercelBlobStore", FakeBlobStore)
    from zendoc import record_storage

    monkeypatch.setattr(record_storage, "VercelBlobStore", FakeBlobStore)
    register_web(client, "patient", "medical-upload@example.com")
    login_web(client, "patient", "medical-upload@example.com")
    page = client.get("/records")
    token = csrf(page.get_data(as_text=True))
    intent_response = client.post(
        "/api/v1/upload-intents",
        json={
            "csrf_token": token,
            "purpose": "medical_record",
            "filename": "blood-test.pdf",
            "mime_type": "application/pdf",
            "size_bytes": len(FakeBlobStore.body),
        },
    )
    assert intent_response.status_code == 201
    intent = intent_response.get_json()
    response = client.post(
        "/records",
        data={
            "csrf_token": token,
            "upload_intent_id": intent["intent_id"],
            "title": "Blood test",
            "category": "Medical report",
            "report_type": "blood_test",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Blood test" in response.data
    with app.app_context():
        record = get_db().execute(
            "SELECT id,stored_filename,file_size FROM medical_records WHERE title=?", ("Blood test",)
        ).fetchone()
        assert record and record["stored_filename"] == intent["pathname"]
        assert record["file_size"] == len(FakeBlobStore.body)
        assert direct_uploads.get_upload_intent(intent["intent_id"])["status"] == "completed"
        record_id = int(record["id"])
    replay = client.post(
        "/records",
        data={
            "csrf_token": token,
            "upload_intent_id": intent["intent_id"],
            "title": "Duplicate blood test",
            "category": "Medical report",
            "report_type": "blood_test",
        },
        follow_redirects=True,
    )
    assert replay.status_code == 200
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) AS c FROM medical_records").fetchone()["c"] == 1
    download = client.get(f"/records/{record_id}/download")
    assert download.status_code == 200
    assert download.data == FakeBlobStore.body


def test_bearer_reports_api_can_finalize_a_direct_medical_upload(tmp_path, monkeypatch):
    app = configured_app(tmp_path)
    client = app.test_client()
    FakeBlobStore.body = b"%PDF-1.7\nAPI report"
    monkeypatch.setattr(direct_uploads, "VercelBlobStore", FakeBlobStore)
    token = api_token(client, "api-report-upload@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    intent_response = client.post(
        "/api/v1/upload-intents",
        headers=headers,
        json={
            "purpose": "medical_record",
            "filename": "api-report.pdf",
            "mime_type": "application/pdf",
            "size_bytes": len(FakeBlobStore.body),
        },
    )
    assert intent_response.status_code == 201
    intent = intent_response.get_json()
    response = client.post(
        "/api/v1/reports",
        headers=headers,
        json={
            "upload_intent_id": intent["intent_id"],
            "title": "API lab report",
            "category": "Medical report",
            "report_type": "blood_test",
        },
    )
    assert response.status_code == 201
    assert response.get_json()["report"]["title"] == "API lab report"
