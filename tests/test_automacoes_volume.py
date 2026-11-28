import pytest

from automacoes import volume


class FakeEndpoint:
    def __init__(self, scalar=0.35, muted=False, *, readback_offset=0):
        self.scalar = scalar
        self.muted = muted
        self.readback_offset = readback_offset
        self.set_calls = []
        self.mute_calls = []

    def GetMasterVolumeLevelScalar(self):
        return self.scalar + self.readback_offset

    def SetMasterVolumeLevelScalar(self, scalar, _event):
        self.set_calls.append(scalar)
        self.scalar = scalar

    def GetMute(self):
        return self.muted

    def SetMute(self, muted, _event):
        self.mute_calls.append(muted)
        self.muted = bool(muted)


def _attach_endpoint(monkeypatch, endpoint):
    monkeypatch.setattr(volume, "obter_dispositivo", lambda: endpoint)


def test_absolute_volume_is_read_back_and_confirmed(monkeypatch):
    endpoint = FakeEndpoint()
    _attach_endpoint(monkeypatch, endpoint)

    message = volume.definir_volume(40)

    assert endpoint.set_calls == [0.4]
    assert volume.obter_volume() == 40
    assert message == "Volume agora em 40%."


def test_relative_increase_and_decrease_use_requested_points(monkeypatch):
    endpoint = FakeEndpoint(scalar=0.35)
    _attach_endpoint(monkeypatch, endpoint)
    assert volume.aumentar_volume(10) == "Volume agora em 45%."
    assert volume.obter_volume() == 45

    endpoint.scalar = 0.35
    assert volume.diminuir_volume(20) == "Volume agora em 15%."
    assert volume.obter_volume() == 15


@pytest.mark.parametrize(
    ("start", "delta", "expected"),
    [(0.95, 10, 100), (0.05, -20, 0), (0.5, 1000, 100), (0.5, -1000, 0)],
)
def test_volume_never_exceeds_zero_or_one_hundred(monkeypatch, start, delta, expected):
    endpoint = FakeEndpoint(scalar=start)
    _attach_endpoint(monkeypatch, endpoint)
    volume.ajustar_volume(delta)
    assert volume.obter_volume() == expected
    assert 0 <= endpoint.scalar <= 1


def test_absolute_volume_is_clamped_to_windows_range(monkeypatch):
    endpoint = FakeEndpoint()
    _attach_endpoint(monkeypatch, endpoint)
    assert volume.definir_volume(150) == "Volume agora em 100%."
    assert endpoint.scalar == 1
    assert volume.definir_volume(-20) == "Volume agora em 0%."
    assert endpoint.scalar == 0


def test_mute_and_unmute_are_verified_from_endpoint_state(monkeypatch):
    endpoint = FakeEndpoint(muted=False)
    _attach_endpoint(monkeypatch, endpoint)
    assert volume.mutar_volume() == "Computador silenciado."
    assert endpoint.muted
    assert volume.desmutar_volume() == "Som reativado."
    assert not endpoint.muted
    assert endpoint.mute_calls == [1, 0]


def test_unavailable_audio_device_returns_a_safe_domain_error(monkeypatch):
    def unavailable(*_args, **_kwargs):
        raise OSError("COM endpoint details must stay in logs")

    monkeypatch.setattr(volume.AudioUtilities, "GetSpeakers", unavailable)
    with pytest.raises(volume.AudioControlError, match="dispositivo de"):
        volume.obter_volume()


def test_set_operation_fails_if_windows_does_not_confirm_requested_level(monkeypatch):
    endpoint = FakeEndpoint(readback_offset=0.1)
    _attach_endpoint(monkeypatch, endpoint)
    with pytest.raises(volume.AudioControlError, match="não confirmou"):
        volume.definir_volume(40)
