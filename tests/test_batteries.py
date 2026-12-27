"""1.28.1: more than one backup battery. Home sensors let you choose only one, so a home with two solar batteries,
or a solar battery and a UPS, had to leave one out. Now you can choose them all. 1.28.2: they're low only when they
all are, so the fullest counts."""
from support import AppTest, FakeHA, server

HOUR = 3600.0


def batt(v, name="Garage battery", eid="sensor.garage_soc"):
    return {"entity_id": eid, "name": name, "state": str(v), "value": str(v), "unit": "%",
            "device_class": "battery", "ok": True}


CUT = {"entity_id": "binary_sensor.mains", "name": "Mains", "state": "off", "value": None, "unit": "",
       "device_class": "power", "ok": True}


def stores():
    return {"warnings": {"enabled": True, "items": []}, "people": 2, "food_days": 10.0, "water_days": 10.0,
            "resilience": {"areas": []}}


class BatteriesTest(AppTest):

    def setUp(self):
        super().setUp()
        self.ha = FakeHA()
        server.HA_TOKEN = "test-token"
        server.HA_API = self.ha.api
        self.mem, self.t = {"band": {}, "held": {}}, 1000000.0

    def tearDown(self):
        self.ha.close()
        super().tearDown()

    def look(self, wait=0.0, **readings):
        self.t += wait
        return server.assess(stores(), {"readings": readings}, self.mem, self.t)

    def test_you_can_choose_several(self):
        role = [r for r in server.SENSOR_ROLES if r[0] == "battery"][0]
        self.assertTrue(role[2])
        both = ["sensor.house_battery_soc", "sensor.garage_battery_soc"]
        self.assertEqual(server.api_ha_sensors_set({"battery": both}, {})["config"]["battery"], both)
        self.assertEqual(server.home_cfg()["battery"], both)

    def test_the_battery_you_had_chosen_is_kept(self):
        with server.tx() as db:   # saved by 1.28.0, as one
            server.set_setting_raw(db, "home_sensors", {"battery": "sensor.powerwall_charge"})
        self.assertEqual(server.home_cfg()["battery"], ["sensor.powerwall_charge"])
        # An older phone app still sending one, as before, is fine too.
        self.assertEqual(server.api_ha_sensors_set({"battery": "sensor.ups_charge"}, {})["config"]["battery"],
                         ["sensor.ups_charge"])

    def test_all_of_them_are_read(self):
        for eid, v in (("sensor.house_battery_soc", 64), ("sensor.garage_battery_soc", 31)):
            self.ha.states[eid] = {"entity_id": eid, "state": str(v),
                                   "attributes": {"unit_of_measurement": "%", "device_class": "battery"}}
        server.api_ha_sensors_set({"battery": ["sensor.house_battery_soc", "sensor.garage_battery_soc"]}, {})
        server.poll_home_sensors()
        got = server.home_snapshot()["readings"]["battery"]
        self.assertEqual([(r["entity_id"], r["value"]) for r in got],
                         [("sensor.house_battery_soc", "64"), ("sensor.garage_battery_soc", "31")])

    def test_low_only_when_they_all_are(self):
        def house(v):
            return batt(v, "House battery", "sensor.house_soc")
        # One still has charge: just the power cut.
        sit = self.look(power=[CUT], battery=[house(80), batt(15)])
        self.assertEqual(sit["level"], 3)
        self.assertNotIn("battery_low", [r["key"] for r in sit["reasons"]])
        # Both under 20%: SEVERE, by the fuller one.
        sit = self.look(wait=15, power=[CUT], battery=[house(18), batt(15)])
        self.assertEqual(sit["level"], 4)
        self.assertIn("Backup batteries low, the fullest at 18%", [r["title"] for r in sit["reasons"]])
        # One charged back up (the sun came out): low no longer, once the half hour's grace is over.
        sit = self.look(wait=HOUR, power=[CUT], battery=[house(60), batt(15)])
        self.assertEqual(sit["level"], 3)
        self.assertNotIn("battery_low", [r["key"] for r in sit["reasons"]])

    def test_one_battery_reads_as_before(self):
        sit = self.look(power=[CUT], battery=[batt(12)])
        self.assertIn("Backup battery at 12%", [r["title"] for r in sit["reasons"]])

    def test_a_battery_that_cant_be_read_is_left_out(self):
        gone = dict(batt(0, "Shed battery", "sensor.shed_soc"), state="unavailable", ok=False)
        sit = self.look(power=[CUT], battery=[gone, batt(70)])
        self.assertEqual(sit["level"], 3)
        sit = self.look(wait=HOUR, power=[CUT], battery=[gone, batt(10)])
        self.assertIn("Backup battery at 10% (Garage battery)", [r["title"] for r in sit["reasons"]])   # only one read

    def test_only_in_a_power_cut(self):
        self.assertEqual(self.look(battery=[batt(5), batt(9, "House battery", "sensor.house_soc")])["level"], 1)

    def test_suggestions_find_solar_batteries(self):
        def row(eid, name):
            return {"entity_id": eid, "name": name, "state": "50", "unit": "%"}
        cands = dict((r[0], []) for r in server.SENSOR_ROLES)
        cands["battery"] = [row("sensor.givtcp_ab1234_soc", "GivTCP AB1234 SOC"),
                            row("sensor.solaredge_storage_level", "SolarEdge storage level"),
                            row("sensor.growatt_state_of_charge", "Growatt state of charge"),
                            row("sensor.ups_battery_charge", "UPS battery charge"),
                            row("sensor.pixel_8_battery_level", "Pixel 8 battery level"),
                            row("sensor.front_door_battery", "Front door battery"),
                            row("sensor.associate_tag_battery", "Associate tag battery")]   # not "soc"
        self.assertEqual(server.suggest_sensors(cands)["battery"],
                         ["sensor.givtcp_ab1234_soc", "sensor.solaredge_storage_level",
                          "sensor.growatt_state_of_charge", "sensor.ups_battery_charge"])

    def test_resilience_still_sees_a_ups(self):
        server.api_ha_sensors_set({"battery": ["sensor.ups_charge", "sensor.house_soc"]}, {})
        ctx = {"home": server.home_cfg(), "ha": True}
        frac, words, _ = server.res_test(("sensors", ["battery"]), ctx)
        self.assertEqual((frac, words), (1.0, "Chosen in Home sensors"))
