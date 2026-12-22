from custom_components.heat_pump_planner.domain.thermostat import Thermostat, follow

LIMITS = (20.0, 24.0)


def test_shifts_from_the_users_setpoint_and_back() -> None:
    state, send = follow(None, 22.5, 1.0, *LIMITS)
    assert send == 23.5
    state, send = follow(state, 23.5, 1.0, *LIMITS)
    assert send is None
    state, send = follow(state, 23.5, -0.5, *LIMITS)
    assert send == 22.0
    state, send = follow(state, 22.0, 0.0, *LIMITS)
    assert send == 22.5
    assert state.base == 22.5


def test_never_shifts_outside_the_limits() -> None:
    assert follow(None, 23.5, 2.0, *LIMITS)[1] == 24.0
    assert follow(None, 20.0, -1.0, *LIMITS)[1] is None


def test_a_setpoint_the_user_chose_outside_the_limits_is_kept() -> None:
    state, send = follow(None, 18.0, -1.0, *LIMITS)
    assert (state.base, send) == (18.0, None)
    assert follow(None, 25.0, 1.0, *LIMITS)[1] is None


def test_a_lost_command_is_sent_again_and_not_taken_for_the_user() -> None:
    state, _ = follow(None, 22.5, 1.0, *LIMITS)
    state, send = follow(state, 22.5, 1.0, *LIMITS)
    assert send == 23.5
    assert state.base == 22.5


def test_a_turned_thermostat_is_left_alone_until_the_offset_changes() -> None:
    state = Thermostat(base=22.5, sent=23.5)
    state, send = follow(state, 22.0, 1.0, *LIMITS)
    assert (state.base, send) == (22.0, None)
    state, send = follow(state, 22.0, 1.0, *LIMITS)
    assert send is None
    state, send = follow(state, 22.0, -0.5, *LIMITS)
    assert send == 21.5
