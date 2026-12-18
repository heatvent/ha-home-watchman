"""Catch-up round after a night round was skipped because the house was busy."""

from datetime import datetime, timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.home_watchman.const import (
    CONF_ACTIVITY_MOTION,
    CONF_AWAY_ALARM,
    CONF_AWAY_PEOPLE,
    CONF_CATCH_UP,
    CONF_END,
    CONF_INTERVAL,
    CONF_NIGHT_ALARM,
    CONF_NIGHT_ARM,
    CONF_NIGHT_ARM_MODE,
    CONF_NOTIFY_SERVICE,
    CONF_START,
    DOMAIN,
)

ALARM = "alarm_control_panel.house"
MOTION = "binary_sensor.hall_motion"


@pytest.fixture(autouse=True)
def _instant_confirms(monkeypatch):
    # Frozen test time never lets the short confirm sleeps finish; make them instant.
    monkeypatch.setattr("custom_components.home_watchman.actions._LOCK_CONFIRM_DELAY", 0)
    monkeypatch.setattr("custom_components.home_watchman.actions._ALARM_CONFIRM_DELAY", 0)


async def _setup(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, interval: int = 60, catch_up: bool = True
) -> tuple[list, list]:
    freezer.move_to(_at(2, 0))
    hass.states.async_set(ALARM, "disarmed")
    hass.states.async_set(MOTION, "off")
    hass.states.async_set("person.someone", "home")
    armed: list[str] = []
    notes: list[str] = []

    async def _arm_home(call):
        armed.append(call.data["entity_id"])
        hass.states.async_set(ALARM, "armed_home")

    async def _notify(call):
        notes.append(call.data["message"])

    hass.services.async_register("alarm_control_panel", "alarm_arm_home", _arm_home)
    hass.services.async_register("notify", "phones_group", _notify)
    data = {
        CONF_START: "01:00:00",
        CONF_END: "05:00:00",
        CONF_INTERVAL: interval,
        CONF_CATCH_UP: catch_up,
        CONF_NOTIFY_SERVICE: "phones_group",
        CONF_ACTIVITY_MOTION: [MOTION],
        CONF_AWAY_PEOPLE: ["person.someone"],
        "when_everyone_away": {CONF_AWAY_ALARM: ALARM, CONF_AWAY_PEOPLE: ["person.someone"]},
        CONF_NIGHT_ALARM: {CONF_NIGHT_ARM: True, CONF_NIGHT_ARM_MODE: "home"},
    }
    entry = MockConfigEntry(domain=DOMAIN, title="Home Watchman", data=data, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return armed, notes


def _at(hour: int, minute: int, second: int = 0) -> datetime:
    return dt_util.as_local(dt_util.utcnow()).replace(hour=hour, minute=minute, second=second, microsecond=0)


async def _move(hass: HomeAssistant, freezer: FrozenDateTimeFactory, when: datetime) -> None:
    freezer.move_to(when)
    async_fire_time_changed(hass, when)
    await hass.async_block_till_done()


async def _motion(hass: HomeAssistant, freezer: FrozenDateTimeFactory, when: datetime) -> None:
    await _move(hass, freezer, when)
    hass.states.async_set(MOTION, "on")
    await hass.async_block_till_done()
    hass.states.async_set(MOTION, "off")
    await hass.async_block_till_done()


async def test_catch_up_arms_after_quiet(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    armed, _notes = await _setup(hass, freezer)
    await _motion(hass, freezer, _at(3, 46))
    await _move(hass, freezer, _at(4, 0, 10))
    assert armed == []
    await _move(hass, freezer, _at(4, 25))
    assert armed == []
    await _move(hass, freezer, _at(4, 32))
    assert armed == [ALARM]


async def test_catch_up_waits_again_after_more_motion(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    armed, _notes = await _setup(hass, freezer)
    await _motion(hass, freezer, _at(3, 30))
    await _move(hass, freezer, _at(4, 0, 10))
    await _motion(hass, freezer, _at(4, 10))
    await _move(hass, freezer, _at(4, 16))
    assert armed == []
    await _move(hass, freezer, _at(4, 56))
    assert armed == [ALARM]


async def test_catch_up_after_last_round_reports(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    armed, notes = await _setup(hass, freezer)
    await _motion(hass, freezer, _at(4, 48))
    await _move(hass, freezer, _at(5, 0, 10))
    assert armed == []
    assert any(note.startswith("Night summary") for note in notes)
    await _move(hass, freezer, _at(5, 34))
    assert armed == [ALARM]
    assert any(note.startswith("Catch-up round:") for note in notes)


async def test_no_catch_up_past_next_round(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    armed, _notes = await _setup(hass, freezer, interval=30)
    await _motion(hass, freezer, _at(3, 55))
    await _move(hass, freezer, _at(4, 0, 10))
    await _move(hass, freezer, _at(4, 29))
    assert armed == []


async def test_no_catch_up_when_option_off(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    armed, _notes = await _setup(hass, freezer, catch_up=False)
    await _motion(hass, freezer, _at(3, 46))
    await _move(hass, freezer, _at(4, 0, 10))
    await _move(hass, freezer, _at(4, 40))
    assert armed == []


async def test_catch_up_with_half_hour_rounds(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    # Round at 4:00 skipped by motion at 3:20; quiet again at 4:05, before the 4:30 round.
    armed, _notes = await _setup(hass, freezer, interval=30)
    await _motion(hass, freezer, _at(3, 20))
    await _move(hass, freezer, _at(3, 30, 10))
    await _move(hass, freezer, _at(4, 0, 10))
    assert armed == []
    await _move(hass, freezer, _at(4, 6))
    assert armed == [ALARM]
