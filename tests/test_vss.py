"""Übersetzung auf LIVIs API v11 (VSS) und Pin-Prüfung."""

import datetime as dt

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from custom_components.headunit.viss import pin_of_der
from custom_components.headunit.vss import to_vss


def test_simple_fields_and_units():
    feed, sets = to_vss({"speedKph": 73, "rangeKm": 380.5, "odometerKm": 123456.7, "fuelPct": 41.6,
                         "baroKpa": 95.2, "lights": True, "nightMode": True, "rpm": None})
    assert feed["Vehicle.Speed"] == 73
    assert feed["Vehicle.Powertrain.Range"] == 380500
    assert feed["Vehicle.TraveledDistance"] == 123456700
    assert feed["Vehicle.Powertrain.FuelSystem.RelativeLevel"] == 42
    assert feed["Vehicle.Exterior.AirPressure"] == 952.0
    assert feed["Vehicle.Body.Lights.Beam.Low.IsOn"] is True
    assert feed["Vehicle.Cabin.Infotainment.HMI.DayNightMode"] == "NIGHT"
    assert feed["Vehicle.Powertrain.CombustionEngine.Speed"] is None     # löschen
    assert sets == {}


def test_gear_and_reverse():
    sel = "Vehicle.Powertrain.Transmission.SelectedGear"
    assert to_vss({"reverse": True, "gear": "R"})[0][sel] == -1
    assert to_vss({"reverse": False, "gear": "P"})[0][sel] == 127
    assert to_vss({"gear": "D"})[0][sel] == 126
    assert to_vss({"gear": 3})[0][sel] == 3
    feed, _ = to_vss({"gear": "M2"})
    assert feed[sel] == 2 and feed["Vehicle.Powertrain.Transmission.GearChangeMode"] == "MANUAL"
    assert to_vss({"reverse": True})[0][sel] == -1
    assert to_vss({"reverse": False})[0][sel] is None


def test_nested_blocks():
    feed, _ = to_vss({
        "tirePressure": {"frontLeftKpa": 650.4, "rearRightKpa": 700},
        "doors": {"frontLeft": True, "hood": False},
        "seatBelts": {"frontRight": True, "rearCenter": False},
        "telltales": {"engine": True, "abs": False, "frontFog": True, "seatBelt": True},
        "turnSignal": "left",
    })
    assert feed["Vehicle.Chassis.Axle.Row1.Wheel.Left.Tire.Pressure"] == 650
    assert feed["Vehicle.Chassis.Axle.Row2.Wheel.Right.Tire.Pressure"] == 700
    assert feed["Vehicle.Cabin.Door.Row1.DriverSide.IsOpen"] is True
    assert feed["Vehicle.Body.Hood.IsOpen"] is False
    assert feed["Vehicle.Cabin.Seat.Row1.PassengerSide.IsBelted"] is True
    assert feed["Vehicle.Cabin.Seat.Row2.Middle.IsBelted"] is False
    assert feed["Vehicle.Cabin.Telltale.Engine.IsOn"] is True
    assert feed["Vehicle.ADAS.ABS.IsError"] is False
    assert feed["Vehicle.Body.Lights.Fog.Front.IsOn"] is True
    assert not any("seatBelt" in k for k in feed)           # keine Entsprechung
    assert feed["Vehicle.Body.Lights.DirectionIndicator.Left.IsSignaling"] is True
    assert feed["Vehicle.Body.Lights.DirectionIndicator.Right.IsSignaling"] is False


def test_gps():
    feed, _ = to_vss({"gps": {"lat": 47.7, "lng": 10.3, "alt": 700.0, "heading": None,
                              "accuracyM": 4.51, "speedMs": 0.0, "satellites": 11,
                              "fixTs": 1765580000000}})
    loc = "Vehicle.CurrentLocation."
    assert feed[loc + "Latitude"] == 47.7 and feed[loc + "Longitude"] == 10.3
    assert feed[loc + "Heading"] is None and feed[loc + "HorizontalAccuracy"] == 4.51
    assert feed[loc + "Speed"] == 0.0 and feed[loc + "GNSSReceiver.SatelliteCount"] == 11
    assert feed[loc + "Timestamp"].endswith("Z")


def test_livi_own_signals_go_to_sets():
    feed, sets = to_vss({"path": "/camera", "key": "playPause", "volume": 0.45,
                         "units": "metric", "temperatureUnit": "c", "displayBrightness": 0.5,
                         "carType": "Diesel", "language": "de"})
    hmi = "Vehicle.Cabin.Infotainment.HMI."
    assert sets == {hmi + "CurrentPage": "/camera", hmi + "Key": "playPause",
                    "Vehicle.Cabin.Infotainment.Media.Volume": 45,
                    hmi + "DistanceUnit": "KILOMETERS", hmi + "TemperatureUnit": "C",
                    hmi + "Brightness": 50.0}
    assert feed == {"Vehicle.Powertrain.FuelSystem.SupportedFuelTypes": ["DIESEL"]}


def test_pin_matches_livi_format():
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "livi.local")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(1)
            .not_valid_before(now).not_valid_after(now + dt.timedelta(days=1))
            .sign(key, hashes.SHA256()))
    import base64, hashlib
    spki = key.public_key().public_bytes(serialization.Encoding.DER,
                                         serialization.PublicFormat.SubjectPublicKeyInfo)
    expect = "sha256//" + base64.b64encode(hashlib.sha256(spki).digest()).decode()
    assert pin_of_der(cert.public_bytes(serialization.Encoding.DER)) == expect


def test_viss_value_is_text():
    from custom_components.headunit.viss import viss_value
    assert viss_value(40) == "40"
    assert viss_value(40.0) == "40"
    assert viss_value(55.5) == "55.5"
    assert viss_value(True) == "true"
    assert viss_value("playPause") == "playPause"
