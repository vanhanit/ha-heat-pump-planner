#include "../../esphome/components/tank_controller/rules.h"
#include <cstdio>
#include <cstdlib>
using namespace esphome::tank_controller;
#define CHECK(x) do { if (!(x)) { std::printf("%s:%d: %s\n", __func__, __LINE__, #x); std::exit(1); } } while (0)

static constexpr int64_t T0 = 1798700400;
static Inputs at(uint32_t uptime, float tank, int64_t now = T0, float outdoor = 6, int status = 1) {
  return {uptime, now, tank, tank + 2, outdoor, status};
}

static void lowest_follows_the_outdoor_temperature() {
  Limits l;
  CHECK(lowest(l, 10) == 48);
  CHECK(std::fabs(lowest(l, -6) - 50.5f) < 0.01f);
  CHECK(lowest(l, -30) == 53);
  CHECK(lowest(l, NAN) == 53);
}
static void adjust_moves_the_whole_line() {
  Rules r; Limits l; Strategy none;
  l.adjust = -2;
  CHECK(lowest(l, 10) == 46 && lowest(l, -30) == 51);
  l.adjust = -40;
  CHECK(lowest(l, 10) == HARD_MIN);
  l.adjust = 3;
  auto o = r.step(at(0, 46.9f), l, none);
  CHECK(o.run && o.target == 51 && o.setpoint == 55);
}
static void strategy_refuses_nonsense() {
  Strategy s;
  CHECK(s.set(T0, 60, {50, 0, 48}));
  CHECK(!s.set(T0, 60, {}));
  CHECK(!s.set(T0, 60, {5}));
  CHECK(!s.set(T0, 60, {480}));
  CHECK(!s.set(T0, 60, {NAN}));
  CHECK(!s.set(0, 60, {50}));
  CHECK(!s.set(T0, 0, {50}));
  CHECK(!s.set(T0, 60, std::vector<float>(MAX_SLOTS + 1, 50)));
  CHECK(s.count == 3 && s.at(T0) == 50);
  CHECK(s.at(T0 + 3600) == 0);
  CHECK(std::isnan(s.at(T0 - 1)) && std::isnan(s.at(T0 + 3 * 3600)));
}
static void local_rules_start_and_stop() {
  Rules r; Limits l; Strategy none;
  CHECK(!r.step(at(0, 47), l, none).run);
  auto on = r.step(at(60, 43.9f), l, none);
  CHECK(on.run && on.setpoint == 52 && on.reason == Reason::RULES);
  CHECK(r.step(at(120, 49.5f), l, none).run);  // minimum run time
  CHECK(!r.step(at(60 + MIN_RUN_S, 49.5f), l, none).run);
  CHECK(!r.step(at(120 + MIN_RUN_S, 40), l, none).run);  // minimum pause
  CHECK(r.step(at(60 + MIN_RUN_S + MIN_OFF_S, 40), l, none).run);
}
static void the_pump_may_run_while_the_compressor_rests() {
  Output rest; rest.setpoint = 50;
  CHECK(!command(rest, STATUS_HEATING).start && !command(rest, STATUS_DEFROST).start);
  for (int status : {0, 1, 2}) {
    auto c = command(rest, status);
    CHECK(c.start && c.setpoint == REST_SETPOINT);
  }
  CHECK(!command(rest, -1).start);  // not known if the compressor runs
  rest.reason = Reason::TOO_HOT;
  CHECK(!command(rest, 1).start);
  Output run; run.run = true; run.setpoint = 50;
  CHECK(command(run, 1).start && command(run, 1).setpoint == 50);
}
static void speed_is_limited_only_in_mild_weather() {
  CHECK(speed_limit(5, 45, 120) == 45 && speed_limit(0, 45, 120) == 45);
  CHECK(speed_limit(-10, 30, 120) == 55 && speed_limit(-20, 30, 120) == 80);
  CHECK(speed_limit(-60, 30, 120) == 120);
  CHECK(speed_limit(0, 30, 120, 2) == 40 && speed_limit(0, 30, 120, 50) == 120);
  CHECK(speed_limit(NAN, 45, 120) == 120 && speed_limit(5, NAN, 120) == 120);  // never too cold
  CHECK(speed_limit(5, 45, 30) == 30);  // the full limit is the highest
  CHECK(std::isnan(speed_limit(5, 45, NAN)));  // not set: nothing to write
}
static void a_tank_that_stays_cold_gets_more_speed() {
  Rules r; Limits l; Strategy none;  // target 48, start at 44, lower half below 46
  auto step = [&](uint32_t minute, float tank) { r.step(at(minute * 60, tank, T0, 6, STATUS_HEATING), l, none); return r.steps_behind(); };
  CHECK(step(0, 43) == 0 && step(20, 43) == 0 && step(39, 43) == 0);
  CHECK(step(40, 43) == 1 && step(59, 43) == 1 && step(60, 43.5f) == 2);
  CHECK(step(80, 44.6f) == 2);  // it gets warmer: enough speed
  CHECK(step(90, 46.5f) == 2 && step(200, 46.5f) == 2);
  CHECK(step(210, 47.5f) == 0);
}
// The evening of 2026-12-24, return temperature every 5 minutes from 16:50. The first
// version of the rule went on to 55 RPS through a defrost and while the tank got warmer.
static void speed_steps_stop_when_the_tank_warms() {
  const float tank[] = {44.7f, 43.9f, 40.9f, 40.5f, 41.4f, 41.7f, 41.1f, 40.9f, 40.8f, 40.8f,
                        41.0f, 41.1f, 41.0f, 41.0f, 41.0f, 41.8f, 42.5f, 43.5f, 42.7f, 39.7f,
                        37.9f, 37.8f, 38.5f, 39.6f, 41.6f, 43.0f, 44.4f, 45.5f};
  Rules r; Limits l; Strategy none;
  l.mild = 47; l.cold = 47; l.start_below = 6;
  int highest = 0;
  for (uint32_t i = 0; i < sizeof(tank) / sizeof(tank[0]); i++) {
    const bool defrost = i >= 17 && i < 20;
    r.step(at(i * 300, tank[i], T0, 6, defrost ? STATUS_DEFROST : STATUS_HEATING), l, none);
    highest = std::max(highest, r.steps_behind());
  }
  CHECK(highest == 2);
}
// 2026-12-24: with a limit of 30 RPS the heat pump did not start for 55 minutes.
static void a_start_and_a_defrost_get_more_speed() {
  Rules r; Limits l; Strategy none;
  auto starting = [&](uint32_t minute, int status) { r.step(at(minute * 60, 43, T0, 6, status), l, none); return r.starting(); };
  CHECK(r.starting());
  CHECK(starting(0, 2) && starting(60, 2));  // for as long as it stands still
  CHECK(starting(61, STATUS_HEATING) && starting(65, STATUS_HEATING) && !starting(66, STATUS_HEATING));
  CHECK(starting(90, STATUS_DEFROST) && starting(100, STATUS_HEATING) && !starting(105, STATUS_HEATING));
  CHECK(starting(120, 0) && starting(121, -1));  // not known: allow a start
}
static void a_stop_by_the_heat_pump_ends_the_charge() {
  Limits l; Strategy none;  // target 48, starts at 44
  auto after = [&](std::vector<int> statuses, float tank, const Strategy &plan) {
    Rules r;
    uint32_t t = 0;
    r.step(at(t, 43, T0, 6, 1), l, none);
    bool run = false;
    for (int status : statuses)
      run = r.step(at(t += 60, tank, T0, 6, status), l, plan).run;
    return run;
  };
  CHECK(!after({3, 4, 3, 0}, 46, none));  // the setpoint was passed after a defrost
  CHECK(!after({3, 4, 0}, 46, none));
  CHECK(!after({3, -1, 0}, 46, none));
  CHECK(after({3, 4, 3}, 46, none));
  CHECK(after({3, -1}, 46, none));  // not known
  CHECK(after({0, 1, 2}, 46, none));  // has not started yet
  CHECK(after({3, 0}, 43.5f, none));  // cold: goes on asking
  CHECK(after({3, 7}, 46, none) && after({3, 6}, 46, none));  // an alarm is not a finished charge
  Strategy hot;
  CHECK(hot.set(T0, 60, {52}));
  CHECK(after({3, 0}, 49, hot) && !after({3, 0}, 51.5f, hot));
  Rules r;
  CHECK(r.step(at(0, 43), l, none).run);
  r.step(at(60, 46, T0, 6, STATUS_HEATING), l, none);
  CHECK(!r.step(at(120, 46, T0, 6, 0), l, none).run);
  CHECK(!r.step(at(180, 43, T0, 6, 2), l, none).run);  // minimum pause
  CHECK(r.step(at(120 + MIN_OFF_S, 43, T0, 6, 2), l, none).run);
}
static void a_tank_that_warms_fast_gets_less_speed() {
  Rules r; Limits l; Strategy none;  // target 48, lower half below 46
  auto step = [&](uint32_t minute, float tank, int status = STATUS_HEATING) {
    r.step(at(minute * 60, tank, T0, 6, status), l, none);
    return r.steps_behind();
  };
  step(0, 38); step(20, 38);
  CHECK(step(40, 38) == 1 && step(60, 38) == 2 && step(80, 38) == 3);
  CHECK(step(100, 39.5f) == 3);  // 1.5 °C: in balance
  CHECK(step(120, 42) == 2 && step(140, 44.5f) == 1);
  CHECK(step(141, 42, STATUS_DEFROST) == 1);
  CHECK(step(142, 42) == 1 && step(162, 45) == 1);  // back after a defrost is not fast warming
  CHECK(step(182, 46.9f) == 1 && step(202, 46.9f) == 1);  // the upper half never raises
  CHECK(step(203, 47.5f) == 0);
  Rules calm;
  for (uint32_t i = 0; i < 4; i++)
    calm.step(at(i * 1200, 36 + 3 * i, T0, 6, STATUS_HEATING), l, none);
  CHECK(calm.steps_behind() == 0);  // never below the limit itself
}
static void a_heat_pump_that_does_not_start_is_not_behind() {
  Rules r; Limits l; Strategy none;
  for (uint32_t minute = 0; minute <= 120; minute++)
    r.step(at(minute * 60, 40, T0, 6, 2), l, none);
  CHECK(r.steps_behind() == 0);
}
static void an_esp_restart_is_not_a_start() {
  Rules r; Limits l; Strategy none;
  r.step(at(0, 43, T0, 6, STATUS_HEATING), l, none);
  CHECK(!r.starting());
}
static void restart_carries_on() {
  Rules r; Limits l; Strategy none;
  CHECK(r.step(at(0, 47, T0, 6, STATUS_HEATING), l, none).run);
  Rules d;
  CHECK(d.step(at(0, 55, T0, 6, STATUS_DEFROST), l, none).run);  // not out of a defrost
}
static void plan_stores_rests_and_ends_in_the_rules() {
  Rules r; Limits l; l.maximum = 52; Strategy s;
  CHECK(s.set(T0, 60, {48, 55, 0}));
  CHECK(!r.step(at(0, 47.5f), l, s).run);
  auto store = r.step(at(3600, 47.5f, T0 + 3600), l, s);
  CHECK(store.run && store.target == 52 && store.reason == Reason::PLAN);  // limited
  auto rest = r.step(at(7200, 50, T0 + 7200), l, s);
  CHECK(!rest.run && rest.target == 48 && rest.reason == Reason::REST);
  CHECK(r.step(at(9000, 43, T0 + 9000), l, s).run);  // tap water comes before price
  CHECK(r.step(at(10800, 45, T0 + 10800), l, s).reason == Reason::RULES);
}
static void a_plan_cannot_go_below_what_the_cold_needs() {
  Rules r; Limits l; Strategy s;
  CHECK(s.set(T0, 60, {40}));
  CHECK(r.step(at(0, 50, T0, -18), l, s).target == 53);
}
static void no_clock_uses_the_rules() {
  Rules r; Limits l; Strategy s;
  CHECK(s.set(T0, 60, {53}));
  CHECK(r.step(at(0, 47, 0), l, s).reason == Reason::RULES);
}
static void lost_sensor_heats_but_a_hot_supply_stops() {
  Rules r; Limits l; Strategy none;
  Inputs in = at(0, NAN); in.supply = NAN;
  auto o = r.step(in, l, none);
  CHECK(o.run && o.reason == Reason::NO_SENSOR && o.setpoint == 52);
  in.uptime_s = 10; in.supply = 64;
  CHECK(!r.step(in, l, none).run);  // at once
}
// Two weeks without Home Assistant: the house must stay warm and not short-cycle.
static void two_weeks_alone() {
  Rules r; Limits l; Strategy s;
  CHECK(s.set(T0, 60, std::vector<float>(48, 50)));
  float tank = 48, lowest_seen = 99, highest = 0; int starts = 0; bool was = false;
  for (uint32_t t = 0; t < 14 * 86400; t += 60) {
    auto o = r.step(at(t, tank, T0 + t, 0, was ? STATUS_HEATING : 1), l, s);
    tank += ((o.run ? 4.0f : 0.0f) - 2.0f) / 60 / 0.29f;
    starts += o.run && !was; was = o.run;
    lowest_seen = std::min(lowest_seen, tank); highest = std::max(highest, tank);
  }
  CHECK(lowest_seen > 43 && highest < 54);
  CHECK(starts < 14 * 24);
}
int main() {
  lowest_follows_the_outdoor_temperature(); adjust_moves_the_whole_line(); speed_is_limited_only_in_mild_weather(); a_tank_that_stays_cold_gets_more_speed(); strategy_refuses_nonsense(); local_rules_start_and_stop();
  a_start_and_a_defrost_get_more_speed(); a_stop_by_the_heat_pump_ends_the_charge(); a_tank_that_warms_fast_gets_less_speed(); a_heat_pump_that_does_not_start_is_not_behind(); an_esp_restart_is_not_a_start(); speed_steps_stop_when_the_tank_warms(); restart_carries_on(); the_pump_may_run_while_the_compressor_rests(); plan_stores_rests_and_ends_in_the_rules(); a_plan_cannot_go_below_what_the_cold_needs();
  no_clock_uses_the_rules(); lost_sensor_heats_but_a_hot_supply_stops(); two_weeks_alone();
  std::puts("ok");
}
