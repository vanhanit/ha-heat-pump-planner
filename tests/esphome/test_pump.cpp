#include "../../esphome/components/charge_pump/model.h"
#include <cstdio>
#include <cstdlib>
using namespace esphome::charge_pump;
#define CHECK(x) do { if (!(x)) { std::printf("%s:%d: %s\n", __func__, __LINE__, #x); std::exit(1); } } while (0)
static const Pump PUMP{{{25, 1.3f, 3}, {38, 8.2f, 6}, {100, 35, 71}}};  // measured

static float total(float heat, float back, float command) {  // W, the same model solved by search
  float q = PUMP.flow(command), d = heat / (WATER * q), t = back + d;
  return 1000 * heat * t / (0.42f * (t + KELVIN)) + PUMP.power(q);  // 0 °C outdoors
}
static void the_curve_goes_through_its_points() {
  for (auto &p : PUMP.curve) {
    CHECK(std::fabs(PUMP.flow(p.command) - p.flow) < 0.01f);
    CHECK(std::fabs(PUMP.power(p.flow) - p.power) < 0.01f);
  }
  for (float c = 25; c <= 100; c += 5) CHECK(std::fabs(PUMP.command(PUMP.flow(c)) - c) < 0.01f);
  CHECK(PUMP.flow(10) == 1.3f && PUMP.flow(120) == 35 && PUMP.power(50) == 71 && PUMP.power(0) == 3);
  CHECK(std::isnan(PUMP.flow(NAN)) && std::isnan(PUMP.power(NAN)));
}
static void best_difference_weighs_pump_against_compressor() {
  const float low = best_delta(PUMP, 8.2f, 3.7f, 11), high = best_delta(PUMP, 8.2f, 12.3f, 32);
  CHECK(low > MIN_OPTIMAL && low < 2.6f);  // lowest compressor speed
  CHECK(high > 3 && high < 3.6f);          // after a defrost
  CHECK(best_delta(PUMP, 8.2f, 3.7f, 100) == MIN_OPTIMAL);
  CHECK(best_delta(PUMP, 8.2f, 3.7f, 0.3f) > 4);  // cheap heat: less flow pays
  CHECK(best_delta(PUMP, 35, 9, 100) > 8.9f);  // the pump can't give more
  CHECK(std::isnan(best_delta(PUMP, NAN, 3.7f, 12)) && std::isnan(best_delta(PUMP, 8, 0.2f, 12)));
}
struct Run { float command, delta; };
static Run settle(float heat, float back, bool driving, uint32_t seconds = 1800) {
  Control c; Inputs in{0, true, 38, NAN, 0, back, 0}; float command = 38, supply = back + 4; Output o;
  for (uint32_t t = 0; t < seconds; t += 10) {
    float d = heat / (WATER * PUMP.flow(driving ? command : 38));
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
  CHECK(settle(2.2f, 47.8f, true).command < 62);  // about 15 l/min
  CHECK(settle(6.5f, 40, true).delta < 8);        // 11 °C at a fixed 38 %
}
static void observing_shows_a_steady_wish() {
  CHECK(std::fabs(settle(6, 40, false).command - settle(6, 40, false, 900).command) < 1);
}
static void defrost_and_standstill_belong_to_the_heat_pump() {
  Control c;
  CHECK(!c.step({0, false, 100, NAN, 45, 46, 0}, PUMP, 30, 0.42f, true).own);
  CHECK(!c.step({0, false, 25, NAN, 45, 46, 0}, PUMP, 30, 0.42f, true).own);
  auto o = c.step({0, true, 100, NAN, 45, 46, 0}, PUMP, 30, 0.42f, true);  // status is late
  CHECK(!o.own && o.command == 100);
  CHECK(!c.step({0, true, 38, NAN, NAN, 46, 0}, PUMP, 30, 0.42f, true).own);
}
static void the_wire_alone_reveals_a_defrost() {
  Control c;
  CHECK(c.step({0, true, 38, 38, 50, 46, 0}, PUMP, 30, 0.42f, true).own);
  auto o = c.step({10, true, 38, 100, 50, 46, 0}, PUMP, 30, 0.42f, true);
  CHECK(!o.own && o.command == 100);
}
static void cooled_water_means_full_speed_whatever_is_reported() {
  Control c;
  CHECK(c.step({0, true, 38, 38, 50, 46, 0}, PUMP, 30, 0.42f, true).command == 38);
  auto o = c.step({10, true, 38, 38, 45, 46, 0}, PUMP, 30, 0.42f, true);
  CHECK(o.own && o.command == 100);
}
static void starts_full_after_a_defrost_and_comes_down() {
  Control c;
  CHECK(!c.step({0, false, 100, 100, 44, 46, 0}, PUMP, 30, 0.42f, true).own);
  CHECK(c.step({10, true, 38, 38, 41, 44, 0}, PUMP, 30, 0.42f, true).command == 100);
  // The compressor slows from 7 to 2.2 kW in 25 minutes, as recorded.
  float command = 100, supply = 44, worst = 0;
  for (uint32_t t = 20; t < 3600; t += 10) {
    float heat = std::max(2.2f, 7 - 4.8f * t / 1500);
    supply += (44 + heat / (WATER * PUMP.flow(command)) - supply) * 0.2f;
    command = c.step({t, true, 38, 38, supply, 44, 0}, PUMP, 30, 0.42f, true).command;
    worst = std::max(worst, supply - 44);
    if (t < 300) CHECK(command > 70);
  }
  CHECK(worst < 8.5f && command < 62);
}
int main() {
  the_curve_goes_through_its_points(); best_difference_weighs_pump_against_compressor(); settles_near_the_cheapest_speed(); observing_shows_a_steady_wish();
  defrost_and_standstill_belong_to_the_heat_pump(); the_wire_alone_reveals_a_defrost();
  cooled_water_means_full_speed_whatever_is_reported(); starts_full_after_a_defrost_and_comes_down();
  std::puts("ok");
}
