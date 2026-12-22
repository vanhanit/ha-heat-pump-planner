#include "../../esphome/components/charge_pump/model.h"
#include <cstdio>
#include <cstdlib>
using namespace esphome::charge_pump;
#define CHECK(x) do { if (!(x)) { std::printf("%s:%d: %s\n", __func__, __LINE__, #x); std::exit(1); } } while (0)
static const Pump PUMP;

static float total(float heat, float back, float command) {  // W, the same model solved by search
  float n = PUMP.speed(command), d = heat / (WATER * PUMP.max_flow * n), t = back + d;
  return 1000 * heat * t / (0.42f * (t + KELVIN)) + PUMP.max_power * n * n * n;  // 0 °C outdoors
}
static void command_and_speed_are_inverse() {
  for (float c = 15; c < 95; c += 5) CHECK(std::fabs(PUMP.command(PUMP.speed(c)) - c) < 0.01f);
}
struct Run { float command, delta; };
static Run settle(float heat, float back, bool driving, uint32_t seconds = 1800) {
  Control c; Inputs in{0, true, 38, 0, back, 0}; float command = 38, supply = back + 4; Output o;
  for (uint32_t t = 0; t < seconds; t += 10) {
    float d = heat / (WATER * PUMP.max_flow * PUMP.speed(driving ? command : 38));
    supply += (back + d - supply) * 0.2f;  // the sensor lags
    in.uptime_s = t; in.supply = supply;
    o = c.step(in, PUMP, 30, 0.42f, driving && t > 0);
    CHECK(o.own); command = o.command;
  }
  return {command, supply - back};
}
static void settles_near_the_cheapest_speed() {
  for (float heat : {2.2f, 4.0f, 5.5f, 6.5f}) {
    Run r = settle(heat, 45, true);
    float best = 1e9; for (float c = 30; c <= 95; c++) best = std::min(best, total(heat, 45, c));
    CHECK(total(heat, 45, r.command) < best + 4);
  }
  CHECK(settle(2.2f, 47.8f, true).command < 45);  // as today
  CHECK(settle(6.5f, 40, true).delta < 8);        // 11 °C at a fixed 38 %
}
static void observing_shows_a_steady_wish() {
  CHECK(std::fabs(settle(6, 40, false).command - settle(6, 40, false, 900).command) < 1);
}
static void defrost_and_standstill_belong_to_the_heat_pump() {
  Control c;
  CHECK(!c.step({0, false, 100, 45, 46, 0}, PUMP, 30, 0.42f, true).own);
  CHECK(!c.step({0, false, 25, 45, 46, 0}, PUMP, 30, 0.42f, true).own);
  auto o = c.step({0, true, 100, 45, 46, 0}, PUMP, 30, 0.42f, true);  // status is late
  CHECK(!o.own && o.command == 100);
  CHECK(!c.step({0, true, 38, NAN, 46, 0}, PUMP, 30, 0.42f, true).own);
}
static void a_cold_supply_after_a_defrost_does_not_slow_the_pump() {
  Control c;
  for (uint32_t t = 0; t < 300; t += 10)
    CHECK(c.step({t, true, 38, 41, 44, 0}, PUMP, 30, 0.42f, true).command == 38);
}
int main() {
  command_and_speed_are_inverse(); settles_near_the_cheapest_speed(); observing_shows_a_steady_wish();
  defrost_and_standstill_belong_to_the_heat_pump(); a_cold_supply_after_a_defrost_does_not_slow_the_pump();
  std::puts("ok");
}
