"""Device licensing and household reachability have independent identities."""

import pytest
from pydantic import ValidationError

from deploy.ha_cn.identity import Activation, DeviceCredential, HAInstance, HARegistry


START = "2024-01-01T00:00:00Z"
LEAP = "2024-02-29T14:30:00Z"
BASE = Activation(schema_version=1, license_id="lic-1", device_id="nas-a", activated_at=START)
LOCAL = DeviceCredential(schema_version=1, license_id="lic-1", device_id="nas-a",
                         credential_ref="vault:device-a", issued_at=START)
MANAGED = dict(family_id="family1", instance_id="ha1", kind="managed", url="http://ha:8123",
               token_ref="vault:ha-a", permissions=("read", "control", "integrations", "upgrade", "backup", "restore"),
               binding_ids=("binding-1",))
EXTERNAL = dict(family_id="family2", instance_id="ha2", kind="external", url="http://other",
                token_ref="vault:ha-b", permissions=("read", "control"), binding_ids=("binding-2",))
REGISTRY = HARegistry(schema_version=1, instances=(HAInstance(**MANAGED), HAInstance(**EXTERNAL)))


@pytest.mark.parametrize("record", [BASE, LOCAL, REGISTRY])
def test_metadata_requires_one_strict_format_version(record):
    raw = record.model_dump_json().encode()
    assert type(record).decode(raw) == record
    with pytest.raises(ValueError, match="duplicate"):
        type(record).decode(b'{"schema_version":1,' + raw[1:])
    with pytest.raises(ValidationError):
        type(record).model_validate(record.model_dump(exclude={"schema_version"}))
    for invalid in (True, 1.0, "1", 2):
        with pytest.raises(ValidationError):
            type(record).model_validate({**record.model_dump(), "schema_version": invalid})


def test_only_successful_changes_consume_slots_and_replays_are_rejected():
    confirmed = BASE.rebind(request_id="same", device_id="nas-a", at=START, succeeded=True)
    assert confirmed.confirmations == ("same",) and not confirmed.transfers
    transfer = dict(request_id="move-1", device_id="nas-b", at=LEAP)
    assert BASE.rebind(**transfer, succeeded=False) is BASE
    moved = BASE.rebind(**transfer, succeeded=True)
    assert len(moved.transfers) == 1 and moved.device_id == "nas-b"
    assert BASE.device_id == "nas-a" and not BASE.transfers
    for request, target, when in (("move-1", "nas-b", LEAP), ("move-1", "nas-c", "2025-02-01T00:00:00Z"),
                                  ("move-2", "nas-c", START), ("move-2", "nas-c", LEAP)):
        with pytest.raises(ValueError, match="duplicate or out-of-order"):
            moved.rebind(request_id=request, device_id=target, at=when, succeeded=True)
    with pytest.raises(ValueError, match="boolean"):
        BASE.rebind(**transfer, succeeded="false")


@pytest.mark.parametrize(("first", "before", "expiry", "after"), [
    ("2023-03-01T00:00:00Z", "2024-02-29T23:59:59Z", "2024-03-01T00:00:00Z", "2024-03-01T00:00:01Z"),
    (LEAP, "2025-02-28T14:29:59Z", "2025-02-28T14:30:00Z", "2025-02-28T14:30:01Z"),
])
def test_two_moves_in_a_rolling_calendar_year(first, before, expiry, after):
    activation = Activation(schema_version=1, license_id="lic-1", device_id="nas-a", activated_at="2023-02-28T00:00:00Z")
    one = activation.rebind(request_id="one", device_id="nas-b", at=first, succeeded=True)
    two = one.rebind(request_id="two", device_id="nas-c", at="2024-02-29T16:00:00Z", succeeded=True)
    with pytest.raises(ValueError, match="12 months"):
        two.rebind(request_id="three", device_id="nas-d", at=before, succeeded=True)
    assert two.rebind(request_id="retry", device_id="nas-c", at=before, succeeded=True).transfers == two.transfers
    three = two.rebind(request_id="three", device_id="nas-d", at=expiry, succeeded=True)
    assert Activation.model_validate_json(three.model_dump_json()) == three
    with pytest.raises(ValueError, match="12 months"):
        three.rebind(request_id="four", device_id="nas-e", at=after, succeeded=True)
    with pytest.raises(ValueError, match="duplicate"):
        three.rebind(request_id="one", device_id="nas-a", at="2027-01-01T00:00:00Z", succeeded=True)


def test_delayed_same_device_confirmation_cannot_move_binding_back():
    confirmed = BASE.rebind(request_id="r1", device_id="nas-a", at=START, succeeded=True)
    moved = confirmed.rebind(request_id="r2", device_id="nas-b", at=LEAP, succeeded=True)
    restored = Activation.decode(moved.model_dump_json().encode())
    with pytest.raises(ValueError, match="duplicate"):
        restored.rebind(request_id="r1", device_id="nas-a", at="2024-03-01T00:00:00Z", succeeded=True)
    assert restored.device_id == "nas-b" and len(restored.transfers) == 1
    assert restored.rebind(request_id="r3", device_id="nas-c", at="2024-03-01T00:00:00Z",
                           succeeded=True).device_id == "nas-c"
    for bad in (("r1", "r1"), ("r2",)):
        with pytest.raises(ValueError, match="duplicate"):
            Activation.model_validate({**moved.model_dump(), "confirmations": bad})


def test_history_cannot_claim_a_different_device_or_skip_a_step():
    one = BASE.rebind(request_id="one", device_id="nas-b", at=LEAP, succeeded=True)
    two = one.rebind(request_id="two", device_id="nas-c", at="2024-11-01T00:00:00Z", succeeded=True)
    with pytest.raises(ValueError, match="current device"):
        Activation.model_validate({**two.model_dump(), "device_id": "nas-x"})
    changed = two.model_dump()
    changed["transfers"][1]["previous_device_id"] = "nas-x"
    with pytest.raises(ValueError, match="discontinuous"):
        Activation.model_validate(changed)


def test_device_credential_stays_outside_family_and_fails_after_round_trip():
    local = LOCAL
    assert BASE.matches(local)
    other = BASE.rebind(request_id="one", device_id="nas-b", at=LEAP, succeeded=True)
    assert not other.matches(local)
    back = other.rebind(request_id="two", device_id="nas-a", at="2025-01-01T00:00:00Z", succeeded=True)
    assert not back.matches(local)
    assert back.matches(DeviceCredential(**{**local.model_dump(), "issued_at": back.bound_since}))
    for key in ("family_id", "instance_id", "activation_code"):
        with pytest.raises(ValidationError):
            DeviceCredential(**local.model_dump(), **{key: "forbidden"})
    with pytest.raises(ValidationError):
        HAInstance(**MANAGED, credential=local)


def test_verified_relocation_and_token_rotation_do_not_replace_the_household():
    registry = HARegistry.model_validate_json(REGISTRY.model_dump_json())
    old = registry.require("family1", "ha1", "upgrade")
    moved = registry.reconnect("family1", "ha1", url="HTTPS://HA.Local:443/", token_ref="vault:ha-new")
    new = moved.require("family1", "ha1", "control")
    assert new.url == "https://ha.local" and new.token_ref == "vault:ha-new"
    assert new.binding_ids == old.binding_ids and new.permissions == old.permissions
    assert moved.instances[1] == registry.instances[1] and old.url == MANAGED["url"]
    renewed = moved.reconnect("family1", "ha1", url=new.url, token_ref="vault:ha-fresh")
    assert renewed.require("family1", "ha1", "read").binding_ids == ("binding-1",)
    with pytest.raises(ValueError, match="updated token"):
        moved.reconnect("family1", "ha1", url=old.url, token_ref=new.token_ref)


@pytest.mark.parametrize(("family", "instance"), [("family2", "ha1"), ("family1", "ha2"), ("family1", "unknown")])
def test_address_is_not_identity(family, instance):
    with pytest.raises(ValueError, match="unregistered"):
        REGISTRY.reconnect(family, instance, url=MANAGED["url"], token_ref="vault:new")


def test_duplicate_or_swapped_endpoints_are_rejected():
    with pytest.raises(ValueError, match="duplicate HA url"):
        REGISTRY.reconnect("family1", "ha1", url="HTTP://OTHER:80/", token_ref="vault:new")
    with pytest.raises(ValueError, match="duplicate HA token_ref"):
        REGISTRY.reconnect("family1", "ha1", url=MANAGED["url"], token_ref=EXTERNAL["token_ref"])


@pytest.mark.parametrize("action", ["integrations", "upgrade", "backup", "restore"])
def test_external_management_is_denied_even_in_serialized_grants(action):
    assert REGISTRY.require("family2", "ha2", "control").kind == "external"
    with pytest.raises(ValueError, match="not permitted"):
        REGISTRY.require("family2", "ha2", action)
    with pytest.raises(ValueError, match="external"):
        HAInstance(**{**EXTERNAL, "permissions": ("read", action)})


@pytest.mark.parametrize("fields", [
    {"url": "http://user:password@ha"}, {"url": "http://ha?token=secret"}, {"url": "http://192.0.2.1"},
    {"url": "http://ha/api/"}, {"url": "file:///etc"}, {"url": "http://ha:70000"},
    {"url": "http://[::1]extra"}, {"url": "https://metadata.google.internal"},
    {"token": "raw"}, {"token_ref": "plaintext"}, {"binding_ids": ("one", "one")},
    {"permissions": ("read", "arbitrary")}, {"permissions": ("read", "read")},
])
def test_malformed_or_secret_fields_are_not_accepted(fields):
    with pytest.raises(ValidationError):
        HAInstance(**{**MANAGED, **fields})
