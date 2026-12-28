# HA Headunit

Home-Assistant-Integration für eine Linux-Headunit mit [LIVI](https://github.com/f-io/LIVI) (Android Auto / CarPlay). Home Assistant schickt Fahrzeugdaten aktiv an die Telemetrie-API von LIVI. LIVI reicht sie an Android Auto und CarPlay weiter, so wie es in einem Serienfahrzeug OBD2 bzw. CAN tun würde. Optional steuert die Integration die Kameraansicht [camview](https://github.com/trinler007/NX01-Headunit/tree/main/services/camview).

## Funktionen

- Ereignisgesteuert: Änderungen der zugeordneten Entitäten gehen sofort an LIVI, innerhalb von 200 ms zu einem Push gebündelt
- Alle 30 s der vollständige Stand – hält LIVI nach einem Neustart aktuell und prüft die Erreichbarkeit
- Einheiten werden umgerechnet (km/h, m/s, mph, kn; °F, K; m, mi; mV)
- Zuordnung in der Oberfläche: Geschwindigkeit, Rückwärtsgang, Gang, Feststellbremse, Licht, Fernlicht, Warnblinker, Blinker, Nachtmodus, Tank, Reichweite, Kilometer-/Tageskilometerstand, Außen-/Kühlwasser-/Öl-/Getriebe-/Ansauglufttemperatur, Batteriespannung, Drehzahl, Verbrauch (aktuell/Durchschnitt, l/h), Ladedruck, Luftdruck, Gaspedal, Glättewarnung, Umgebungshelligkeit, Dimmer, Displayhelligkeit (auch aus einer Licht-Entität). Alles optional – nur verknüpfen, was es gibt
- **Allgemein**: Kraftstoff (`carType`, z. B. Diesel – Android Auto nutzt ihn für Tankstopps), Einheiten, Temperatureinheit, Sprache
- **Türen & Gurte** (je Tür/Haube/Heck offen, je Sitz angelegt) für LIVIs Fahrzeugansicht
- **Reifendruck** je Rad (bar/psi/kPa) als Fahrzeugsensor an Android Auto (LIVI selbst zeigt keine Druckwerte an) und als **Warnleuchte** im LIVI-Dashboard – aus eigener Entität oder aus Mindest-/Höchstdruck
- **Warnleuchten** im LIVI-Dashboard (Motor, Öldruck, Kühlwasser, Ladekontrolle, Bremse, Bremsbelag, ABS, ESP, Vorglühen, Choke, Gurt, Airbag, Seitenairbag, Beifahrerairbag aus, Stand-/Parklicht, Fernlichtassistent, Nebel, Scheibenheizung) aus beliebigen Entitäten
- **GPS direkt aus HA-Teltonika** (ab 0.14, NMEA): jeder Fix kommt per internem Signal ohne Umweg über Entitäten und Recorder an (Breite, Länge, Höhe, Geschwindigkeit, Kurs, Satelliten, Genauigkeit ≈ HDOP × 5 m). Alternativ aus einem `device_tracker`, optional Höhe, Geschwindigkeit, Kurs, Genauigkeit aus eigenen Sensoren
- **GPS-Wiederholung** (Standard an): LIVI gibt nur geänderte Positionen an Android Auto weiter. Steht das Fahrzeug, wechselt das Handy sonst auf sein eigenes GPS und die Position springt. Die Integration wiederholt die letzte Position daher sekündlich mit minimal veränderter Genauigkeit (±0,01 m), solange die Quelle frisch ist (≤ 10 s). Jede Sendung, die der vorigen gleicht, wird so verändert – LIVI verwirft gleiche Positionen
- **Kurs**: aus dem GPS erst ab 2 m/s; im Stand optional aus einem Kompass-Sensor (Ausrichtung geografisch), sonst keiner. Ein Kurs von 0° im Stand ließ Android die Fahrzeugposition nach wenigen Sekunden verwerfen („GPS wird gesucht“)
- **Tasten**: Wiedergabe/Pause, Weiter, Zurück, Sprachassistent, Anruf annehmen/ablehnen, Startseite, Zurück, Telefon wechseln als Button-Entitäten; alle LIVI-Tasten über `headunit.press_key`. Mit Android Auto im Vordergrund gehen sie ans Handy
- **Funk-Overlay**: Streifen oben oder unten über LIVI, halbtransparent, mit dem DMR-Verkehr aus [HA-HAM-Hotspot](https://github.com/trinler007/HA-HAM-Hotspot) – je Zeitschlitz Rufzeichen, Name, Land mit Flagge, TG, Dauer (läuft mit), BER und der letzte Anrufer. Schalter „Funk-Overlay“; Optionen: Entitäts-Präfix (wie beim Live Caller Board, Standard `sensor.dmr_hotspot`), Position, Breite (zentriert, z. B. 70 % für freie Bedienelemente am Rand), Deckkraft, „nur bei aktivem Ruf“ mit Nachlauf (zählt auch kurze Rufe, die der Hotspot nur noch als „Last Caller“ meldet; Reaktionszeit hängt am Abfrageintervall von HA-HAM-Hotspot, für das Overlay 2 s empfohlen). Braucht den Agent ab 12.12.2026 (`nx01-overlay`)
- **Steuerpanel auf der Kameraseite** (z. B. Entsorgung): seitliche Bedienfläche über LIVI, solange per Schalter das zugeordnete camview-Layout (Standard `entsorgen`) gezeigt wird. Füllstand als Balken (rot ab einstellbarem Wert), Ventil **Öffnen/Schließen** (`valve.*` oder `switch.*`, wählt die Stellung vor), **Ventil anfahren** (Stromversorgung der Ventile, `switch.*`, optional automatisch wieder aus nach n s), weitere Sensoren nur zur Anzeige (in % als kleiner Balken, sonst als Text). Das Panel zeigt immer den Stand aus HA; getippte Tasten bleiben bis zur Rückmeldung markiert. **Ab der Sperrgeschwindigkeit (Standard 3 km/h, Zuordnung „Geschwindigkeit“) gesperrt** – angezeigt und zusätzlich in HA geprüft. Der Agent meldet Antippen über einen lokalen Webhook (nur aus dem lokalen Netz, zufällige ID); die HA-Adresse dafür ist die interne URL von HA oder wird in den Optionen angegeben (die Headunit muss sie erreichen, `homeassistant.local` geht über Segmentgrenzen nicht). Braucht den Agent ab 13.12.2026 (Touch im `nx01-overlay`)
- **Android Auto über WLAN** (Schalter „Android Auto über WLAN“): Android Auto über das normale Fahrzeug-WLAN statt über den Hotspot der Headunit – das Handy behält sein Internet. Hintergrund: Bei Wireless AA per Bluetooth tritt das Handy dem Hotspot nur als lokales Netz ohne Internet bei (`WifiNetworkSpecifier` von Android Auto), auch wenn LIVI Internet Sharing anbietet. Stattdessen am Handy in den Android-Auto-Entwicklereinstellungen „Server für Infotainmentsystem“ starten (lauscht auf TCP 5277) und in LIVI „automatisch verbinden“ ausschalten. Ist der Schalter an, lässt HA den Agent Handy und LIVI verbinden und versucht es alle 10 s erneut (sofort, wenn sich die IP ändert). Die Handy-IP kommt aus dem Sensor „WLAN-IP-Adresse“ der HA-Companion-App (mehrere Handys möglich, das erste erreichbare gewinnt). Attribute: Verbindung, Handy, seit, Fehler. **Der Server am Handy prüft die Gegenstelle nicht** – nur in einem vertrauenswürdigen Netz. Braucht den Agent ab 14.12.2026
- **Fahrzeugstatus-Overlay** (Optionen → Fahrzeugstatus-Overlay, Schalter „Fahrzeugstatus“): Draufsicht des Fahrzeugs seitlich über LIVI, ohne Beschriftungen. Offene Türen, Klappen, Staukästen und Plattform rot, offene Fenster und Dachluke blau, nicht abgesperrte Schlösser als rotes offenes Vorhängeschloss, verbundener Landstrom als Blitz. Die Elemente und ihre Lage kommen vom Agent (`vehicle.toml` auf der Headunit); hier wird jedem eine Entität zugeordnet (`binary_sensor`, `cover`, `lock`, `switch`, `sensor` > 0 …; „Umgekehrt auswerten“ für Sensoren, deren „an“ zu/abgesperrt heißt; unbekannt zählt nicht als Warnung). Erscheint bei jedem neuen Warnereignis, verschwindet, wenn alles erledigt ist oder es geschlossen wird – mit der Taste im Overlay (Webhook, nur lokal) oder Schalter aus (z. B. per Taster). Danach erst beim nächsten neuen Ereignis wieder, auch über HA-Neustarts. Attribute: Warnungen, quittierte Warnungen, Fehler. Braucht den Agent ab 28.12.2026
- **Wartung an LIVI** (ab v11, Optionen → Wartung an LIVI): LIVIs Wartungsseite (Einstellungen → Fahrzeug → Wartung) aus den Aufgaben-Sensoren von [HA-TravelLog](https://github.com/trinler007/HA-TravelLog). Gesendet werden fällig ja/nein (eine ausgewählte Aufgabe überfällig), der kleinste Rest in km (letzter Kilometerstand + Intervall − aktueller Kilometerstand aus der Zuordnung „Kilometerstand“), die kleinste Restzeit (letztes Datum + Intervall in Monaten) und für die Aufgabe Motoröl die Ölwechsel-Restzeit. Überfälliges geht negativ raus, LIVI zeigt es als „überfällig“. Fehlende Angaben werden nicht geschätzt. Nur Fahrzeugaufgaben wählen, keine Ausrüstung
- **Lautstärke**: Regler (0–100 %), Tasten „Lauter“/„Leiser“ (5 %) und `headunit.set_volume` (`level` 0–1 oder `step`). LIVI meldet Änderungen am Gerät nicht zurück; Grundlage ist der zuletzt aus HA gesetzte Wert
- Rückwärtsgang (Entität oder Schalter) wählt das camview-Layout; mit camview als virtueller Kamera holt LIVI das Bild selbst nach vorn (`autoSwitchOnReverse`)
- Schalter zum Übersteuern: **Rückwärtsgang** und **Nachtmodus** – Ein erzwingt den Wert (z. B. zum Simulieren oder per Taster als Übergangslösung), Aus gibt wieder die zugeordnete Entität frei
- **Meldungen** (`headunit.notify`, Stufe info/warning/critical) mittig über LIVI – auch über Android Auto; benötigt den Agent auf der Headunit (nx01-agent)
- **Fahrzeugansicht**: HA-Dashboard vollflächig über LIVI (`headunit.view_show`/`view_hide`, Schalter „Fahrzeugansicht“)
- **Kameralayouts als Schalter**: je Layout aus camview ein Schalter „Kamera <Layout>“. Ein zeigt das Layout und öffnet LIVIs Kameraseite, Aus kehrt zu Android Auto zurück; höchstens einer ist aktiv. Nach dem Rückwärtsgang kehrt das gewählte Layout zurück. Gut geeignet für Taster (z. B. ESPHome)
- **Ein/Aus**: Tasten „Herunterfahren“ und „Neustart“ (über den Agent) sowie „Einschalten (Wake-on-LAN)“. Die MAC-Adresse lernt die Integration vom Agent; die Broadcast-Adresse muss im Netzsegment der Headunit liegen (Optionen → Meldungen & Fahrzeugansicht). Auf der Headunit setzt `nx01-wol.service` Wake-on-LAN bei jedem Start; zusätzlich im BIOS aktivieren
- **Gesundheit der Headunit** (über den Agent, alle 30 s): CPU-Auslastung, CPU-Temperatur, Last, Arbeitsspeicher, Datenträger (belegt/frei), letzter Start, SSD-Temperatur, -Verschleiß und -Betriebsstunden (SMART); Problem-Sensoren „Dienste“ (LIVI, camview, Sendspin, Agent … laufen?) und „SSD-Zustand“
- **Wartung**: Update-Entitäten „Betriebssystem“ (Debian-Pakete), „LIVI“ und „Headunit-Software“ mit Installieren-Knopf, Sensor „Ausstehende OS-Updates“, „Neustart erforderlich“, Taste „Nach Updates suchen“. Die Headunit prüft selbst alle 6 h (`nx01-update-check.timer`); der letzte Stand bleibt sichtbar, wenn sie aus ist
- Diagnose: `LIVI erreichbar`, `camview erreichbar`, `Agent erreichbar`
- Aktionen: `headunit.push_telemetry`, `headunit.press_key`, `headunit.set_volume`, `headunit.camera_show`, `headunit.camera_hide`, `headunit.notify`, `headunit.view_show`, `headunit.view_hide`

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

# Entsorgungskamera (nur Inhalt der virtuellen Kamera, LIVI-Seite bleibt)
action: headunit.camera_show
data:
  layout: entsorgen

# Taster am Armaturenbrett: Rangieren ein/aus
action: switch.toggle
target:
  entity_id: switch.headunit_kamera_rangieren

# ESP32-Tasterleiste: Sprachassistent bzw. leiser
action: headunit.press_key
data:
  key: voiceAssistant
---
action: headunit.set_volume
data:
  step: -0.05

# Headunit einschalten bzw. herunterfahren
action: button.press
target:
  entity_id: button.headunit_einschalten_wake_on_lan
```

Voraussetzung für das Öffnen der Kameraseite: LIVI mit dem Telemetriefeld `path` (aktuelle Versionen).

## LIVI ab v11 (neue API)

LIVI v11 ersetzt die HTTP-Telemetrie (Port 4000) durch eine API nach COVESA VISS/VSS (HTTPS, Port 6443, Token und Zertifikats-Pin). HA-Headunit spricht beide:

- **Automatisch (Standard):** Liefert der Agent Token und Pin (`GET /livi/credentials`, er erzeugt beides selbst mit `livi-core api`), nutzt die Integration v11, sonst die alte API. Wechsel (LIVI-Update in die eine oder andere Richtung) erkennt sie spätestens nach einer Minute ohne Verbindung; Token und Pin werden alle 6 h abgeglichen und bei Ablehnung sofort erneuert.
- **Ohne Agent:** Optionen → LIVI-API: Token (`livi-core api token provide actuate`) und Pin (`livi-core api pin`) eintragen.
- Die Optionen (Entitäten, GPS, Tasten …) bleiben gleich; intern werden die Werte auf VSS-Pfade und -Einheiten übersetzt (z. B. Reichweite in m, Gang `SelectedGear` 127/126/−1/0). Fahrzeugwerte gehen per Feed (`provide`), Seite, Taste, Lautstärke, Einheiten und Displayhelligkeit per Set (`actuate`).
- Mit v11 liest die Integration die **tatsächliche Lautstärke** aus LIVI, auch wenn sie am Gerät geändert wurde.
- Ohne Entsprechung in VSS 6.1 und LIVIs Erweiterung entfallen in v11: Warnleuchten Öldruck, Gurt (Gurte einzeln gehen), Bremsbelag, Beifahrerairbag aus; Glättewarnung; Sprache (in v11 nur lesbar).
- Das Attribut `api` des Sensors „LIVI erreichbar“ zeigt, welche API gerade genutzt wird.

## Dashboard

Fertige Bedienung und Statusanzeige (nur Standardkarten) – Medien, Lautstärke, Telefon, Kameralayouts, Zustand, Wartung, Ein/Aus:

- [`examples/dashboard-view.yaml`](examples/dashboard-view.yaml): eigene Ansicht mit Abschnitten (empfohlen; im YAML-Editor der Ansicht einfügen)
- [`examples/dashboard-card.yaml`](examples/dashboard-card.yaml): dasselbe als eine Karte (vertical-stack) für bestehende Ansichten – über „Karte hinzufügen → Manuell“, nicht in den YAML-Editor eines Abschnitts

## Lizenz

Apache License 2.0, siehe [LICENSE](LICENSE).
