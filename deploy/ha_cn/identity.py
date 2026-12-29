"""Offline metadata contracts. Identity, consent and the UTC clock come from trusted callers."""

from calendar import monthrange
from datetime import datetime
from ipaddress import ip_address, ip_network
import re
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator

from .fields import ID, Record, Timestamp


VaultRef = Annotated[str, Field(pattern=r"^vault:[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]
Action = Literal["read", "control", "integrations", "upgrade", "backup", "restore"]


class DeviceCredential(Record):
    """Device-local metadata only. Neither the credential nor its reference belongs in a family backup."""

    schema_version: int = Field(ge=1, le=1)
    license_id: ID
    device_id: ID
    credential_ref: VaultRef
    issued_at: Timestamp


class Transfer(Record):
    request_id: ID
    previous_device_id: ID
    device_id: ID
    at: Timestamp


def _within_year(start: str, end: str) -> bool:
    # A transfer on February 29 expires on February 28 at the same UTC time.
    first, now = datetime.fromisoformat(start), datetime.fromisoformat(end)
    if now.year != first.year + 1:
        return now.year == first.year
    day = min(first.day, monthrange(now.year, first.month)[1])
    return now < first.replace(year=now.year, day=day)


class Activation(Record):
    """One server-side license. Serialize successful transfers in a per-license transaction."""

    schema_version: int = Field(ge=1, le=1)
    license_id: ID
    device_id: ID
    activated_at: Timestamp
    transfers: tuple[Transfer, ...] = ()
    # Retain successful no-op request IDs independently of the transfer quota.
    confirmations: tuple[ID, ...] = ()

    @model_validator(mode="after")
    def _history(self) -> Self:
        seen = set(self.confirmations)
        if len(seen) != len(self.confirmations):
            raise ValueError("duplicate same-device confirmation")
        last = self.activated_at
        for i, change in enumerate(self.transfers):
            if change.request_id in seen or change.at <= last:
                raise ValueError("duplicate or out-of-order transfer")
            if change.previous_device_id == change.device_id:
                raise ValueError("same-device operations are not transfers")
            if i and self.transfers[i - 1].device_id != change.previous_device_id:
                raise ValueError("discontinuous transfer history")
            if i >= 2 and _within_year(self.transfers[i - 2].at, change.at):
                raise ValueError("two transfers already used in the past 12 months")
            seen.add(change.request_id)
            last = change.at
        if self.transfers and self.device_id != self.transfers[-1].device_id:
            raise ValueError("current device does not match transfer history")
        return self

    @property
    def bound_since(self) -> str:
        return self.transfers[-1].at if self.transfers else self.activated_at

    def matches(self, credential: DeviceCredential) -> bool:
        """Compare metadata after credential verification, including a return to an old device."""
        return (self.license_id == credential.license_id and self.device_id == credential.device_id
                and credential.issued_at >= self.bound_since)

    def rebind(self, *, request_id: str, device_id: str, at: str, succeeded: bool) -> Self:
        change = Transfer(request_id=request_id, previous_device_id=self.device_id, device_id=device_id, at=at)
        if not isinstance(succeeded, bool):
            raise ValueError("expected a boolean transfer result")
        if (request_id in self.confirmations or any(t.request_id == request_id for t in self.transfers)
                or at < self.bound_since):
            raise ValueError("duplicate or out-of-order transfer")
        if not succeeded:
            return self
        if device_id == self.device_id:
            return type(self).model_validate({**self.model_dump(), "confirmations": (*self.confirmations, request_id)})
        return type(self).model_validate({**self.model_dump(), "device_id": device_id,
                                          "transfers": (*self.transfers, change)})


_LAN = tuple(ip_network(block) for block in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7",
))


class HAInstance(Record):
    family_id: ID
    instance_id: ID
    kind: Literal["managed", "external"]
    url: Annotated[str, Field(max_length=1024)]
    token_ref: VaultRef
    permissions: tuple[Action, ...]
    binding_ids: tuple[ID, ...] = ()

    @field_validator("url")
    @classmethod
    def _origin(cls, value: str) -> str:
        """Canonical HTTP origin, no credentials, path or parameters. Check DNS at connection time."""
        if not re.fullmatch(r"https?://[a-z0-9.\[\]:-]+/?", value, re.I | re.ASCII):
            raise ValueError("expected a bare HA origin")
        parts = urlsplit(value)
        host, port = parts.hostname or "", parts.port
        if not host or len(host) > 253 or port == 0 or parts.netloc.endswith(":"):
            raise ValueError("invalid HA address")
        if ":" in host and not re.fullmatch(r"\[[0-9a-f:.]+\](?::[0-9]+)?", parts.netloc.lower()):
            raise ValueError("invalid HA IPv6 address")
        if ":" in host or host.replace(".", "").isdigit():
            address = ip_address(host)
            if not any(address in block for block in _LAN) or str(address) == "fd00:ec2::254":
                raise ValueError("HA address must be local")
            host = f"[{address}]" if address.version == 6 else str(address)
        elif (not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                      for label in host.split("."))
              or host in {"metadata", "metadata.google.internal", "instance-data.ec2.internal"}
              or re.fullmatch(r"(?:0x[0-9a-f]+|\d+)(?:\.(?:0x[0-9a-f]+|\d+))*", host)):
            raise ValueError("invalid HA host")
        default = 443 if parts.scheme == "https" else 80
        return f"{parts.scheme}://{host}" + (f":{port}" if port and port != default else "")

    @model_validator(mode="after")
    def _scope(self) -> Self:
        permissions = set(self.permissions)
        if "read" not in permissions or len(permissions) != len(self.permissions):
            raise ValueError("expected unique permissions including read")
        if self.kind == "external" and permissions - {"read", "control"}:
            raise ValueError("external HA cannot be managed")
        if len(set(self.binding_ids)) != len(self.binding_ids):
            raise ValueError("duplicate binding")
        return self


class HARegistry(Record):
    """One controller's local registry. Never infer a household or instance from an address."""

    schema_version: int = Field(ge=1, le=1)
    instances: tuple[HAInstance, ...]

    @model_validator(mode="after")
    def _unique(self) -> Self:
        for key in ("instance_id", "url", "token_ref"):
            if len({getattr(item, key) for item in self.instances}) != len(self.instances):
                raise ValueError(f"duplicate HA {key}")
        return self

    def require(self, family_id: str, instance_id: str, action: Action) -> HAInstance:
        for item in self.instances:
            if (item.family_id, item.instance_id) == (family_id, instance_id):
                if action not in item.permissions:
                    raise ValueError("HA operation not permitted")
                return item
        raise ValueError("unregistered family or HA instance")

    def reconnect(self, family_id: str, instance_id: str, *, url: str, token_ref: str) -> Self:
        """Only after verifying the remote identity and storing the credential for the new origin."""
        old = self.require(family_id, instance_id, "read")
        new = HAInstance.model_validate({**old.model_dump(), "url": url, "token_ref": token_ref})
        if new.url != old.url and new.token_ref == old.token_ref:
            raise ValueError("new HA address requires an updated token reference")
        return type(self)(schema_version=self.schema_version,
                          instances=tuple(new if item is old else item for item in self.instances))
