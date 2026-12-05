# HA Headunit

Home-Assistant-Integration für eine Linux-Headunit mit [LIVI](https://github.com/f-io/LIVI) (Android Auto / CarPlay). Home Assistant schickt Fahrzeugdaten aktiv an die Telemetrie-API von LIVI. LIVI reicht sie an Android Auto und CarPlay weiter, so wie es in einem Serienfahrzeug OBD2 bzw. CAN tun würde. Optional steuert die Integration die Kameraansicht [camview](https://github.com/trinler007/NX01-Headunit/tree/main/services/camview).

## Funktionen

- Ereignisgesteuert: Änderungen der zugeordneten Entitäten gehen sofort an LIVI, innerhalb von 200 ms zu einem Push gebündelt
- Alle 30 s der vollständige Stand – hält LIVI nach einem Neustart aktuell und prüft die Erreichbarkeit
- Einheiten werden umgerechnet (km/h, m/s, mph, kn; °F, K; m, mi; mV)
- Zuordnung in der Oberfläche: Geschwindigkeit, Rückwärtsgang, Gang, Feststellbremse, Licht, Fernlicht, Warnblinker, Nachtmodus, Tank, Reichweite, Kilometerstand, Außen-/Kühlwassertemperatur, Batteriespannung, Drehzahl
- **Reifendruck** je Rad (bar/psi/kPa) als Fahrzeugsensor an Android Auto (LIVI selbst zeigt keine Druckwerte an) und als **Warnleuchte** im LIVI-Dashboard – aus eigener Entität oder aus Mindest-/Höchstdruck
- **Warnleuchten** im LIVI-Dashboard (Motor, Öldruck, Kühlwasser, Ladekontrolle, Bremse, ABS, ESP, Vorglühen, Gurt, Airbag, Licht, Nebel, Scheibenheizung) aus beliebigen Entitäten
- GPS aus einem `device_tracker` (z. B. HA-Teltonika), optional Höhe, Geschwindigkeit, Kurs, Genauigkeit aus eigenen Sensoren
- Rückwärtsgang (Entität oder Schalter) wählt das camview-Layout; mit camview als virtueller Kamera holt LIVI das Bild selbst nach vorn (`autoSwitchOnReverse`)
- Schalter zum Übersteuern: **Rückwärtsgang** und **Nachtmodus** – Ein erzwingt den Wert (z. B. zum Simulieren oder per Taster als Übergangslösung), Aus gibt wieder die zugeordnete Entität frei
- **Meldungen** (`headunit.notify`, Stufe info/warning/critical) mittig über LIVI – auch über Android Auto; benötigt den Agent auf der Headunit (nx01-agent)
- **Fahrzeugansicht**: HA-Dashboard vollflächig über LIVI (`headunit.view_show`/`view_hide`, Schalter „Fahrzeugansicht“)
- Diagnose: `LIVI erreichbar`, `camview erreichbar`, `Agent erreichbar`
- Aktionen: `headunit.push_telemetry`, `headunit.camera_show`, `headunit.camera_hide`, `headunit.notify`, `headunit.view_show`, `headunit.view_hide`

## Installation

HACS → Benutzerdefiniertes Repository `https://github.com/trinler007/HA-Headunit` (Integration) → installieren → neu starten → Integration „Headunit (LIVI)“ hinzufügen.

Danach unter **Konfigurieren**: Fahrzeugdaten, GPS und Kameras zuordnen.

## Sicherheit

Die Telemetrie-API von LIVI (Port 4000) hat keine Authentifizierung. Wer sie erreicht, kann z. B. `reverse` setzen. Auf der Headunit den Port per Firewall nur für Home Assistant öffnen.

## Beispiele

```yaml
# Einzelwerte manuell
action: headunit.push_telemetry
data:
  data:
    notification:
      title: Frost
      text: Glatteisgefahr
      symbol: snowflake
      open: true

# Meldung (critical bleibt bis Antippen)
action: headunit.notify
data:
  title: Kühlschrank offen
  message: Tür seit 2 Minuten offen
  level: warning

# Abfahrbereitschaft bei Zündung an
action: headunit.view_show
data:
  path: /lovelace/abfahrt

# Entsorgungskamera
action: headunit.camera_show
data:
  layout: entsorgen
```

## Lizenz

Apache License 2.0, siehe [LICENSE](LICENSE).
