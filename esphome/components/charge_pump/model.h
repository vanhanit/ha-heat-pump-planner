#pragma once
// How fast the charge pump should run. Plain C++ without ESPHome, tested on a
// computer (tests/esphome). Needs nothing from Home Assistant.
//
// More flow lowers the supply temperature and saves compressor electricity, but
// the pump's own power grows with the cube of its speed. At a given heat output:
//   compressor: rises by the share s per °C of supply, so dP/d(dT) = s * P_el
//   pump:       P_p ~ 1 / dT^3,                       so dP/d(dT) = -3 * P_p / dT
// The sum is lowest at dT_opt = (3 * P_p * dT^3 / (s * P_el)) ^ (1/4).
#include <algorithm>
#include <cmath>
#include <cstdint>

namespace esphome::charge_pump {

static constexpr float KELVIN = 273.15f;
static constexpr float WATER = 4.12f / 60.0f;  // kW per l/min and °C
static constexpr float MIN_OPTIMAL = 3.0f;
static constexpr float MAX_OPTIMAL = 10.0f;
static constexpr float DEADBAND = 0.3f;   // °C
static constexpr float STEP_UP = 10.0f;   // %-points per step
static constexpr float STEP_DOWN = 3.0f;  // slower: too little flow is the worse mistake
static constexpr uint32_t STEP_S = 30;    // the return needs time to answer
static constexpr float FULL = 95.0f;      // a command this high is a defrost
static constexpr float COOLED = 0.5f;     // °C the supply is under the return
static constexpr uint32_t SETTLE_S = 60;  // after a start or a defrost

struct Pump {
  float slowest{0.46f};  // speed at 15 % command, as a share of the highest
  float max_power{80};   // W at full speed
  float max_flow{13.8f};  // l/min at full speed

  float speed(float command) const {
    return this->slowest + (1 - this->slowest) * (std::clamp(command, 15.0f, 95.0f) - 15) / 80;
  }
  float command(float speed) const {
    if (speed >= 1)
      return 100;
    return 15 + 80 * (std::max(speed, this->slowest) - this->slowest) / (1 - this->slowest);
  }
};

inline float optimal_delta(const Pump &pump, float command, float delta, float supply, float outdoor,
                           float efficiency) {
  const float n = pump.speed(command);
  const float lift = std::max(supply - outdoor, 10.0f);
  const float heat = WATER * pump.max_flow * n * delta;  // kW
  const float electricity = 1000 * heat * lift / (efficiency * (supply + KELVIN));
  if (!(electricity > 50) || delta < 1)
    return NAN;
  const float share = 1 / lift - 1 / (supply + KELVIN);
  const float pump_power = pump.max_power * n * n * n;
  const float best = std::pow(3 * pump_power * delta * delta * delta / (share * electricity), 0.25f);
  return std::clamp(best, MIN_OPTIMAL, MAX_OPTIMAL);
}

struct Inputs {
  uint32_t uptime_s{0};
  bool heating{false};  // status 3; anything else is left to the heat pump
  float command{NAN};   // what the heat pump asks of its pump, %, from Modbus
  float wire{NAN};      // the same, read on its wire: at once, not every 10 s
  float supply{NAN};
  float back{NAN};
  float outdoor{NAN};
};

struct Output {
  bool own{false};      // false: let the heat pump's own signal through
  float command{NAN};   // %
  float optimal{NAN};   // °C
};

class Control {
 public:
  // `driving`: the last command really went to the pump (else the heat pump's did).
  Output step(const Inputs &in, const Pump &pump, float lowest, float efficiency, bool driving) {
    Output out;
    out.command = in.command;
    if (in.wire >= FULL)
      out.command = in.wire;
    // Any one sign of a defrost is enough: the status, Modbus or the wire.
    const bool full = in.command >= FULL || in.wire >= FULL;
    if (full)
      this->defrosted_ = true;
    if (!in.heating || full || std::isnan(in.command) || std::isnan(in.supply) || std::isnan(in.back)) {
      this->active_ = false;
      return out;
    }
    if (!this->active_) {
      this->active_ = true;
      this->since_s_ = this->stepped_s_ = in.uptime_s;
      // After a defrost the compressor runs its fastest: start high, come down.
      this->command_ = this->defrosted_ ? 100.0f : std::max(in.command, lowest);
      this->defrosted_ = false;
    }
    const float actual = driving ? this->command_ : in.command;
    const float delta = in.supply - in.back;
    const float outdoor = std::isnan(in.outdoor) ? 0.0f : in.outdoor;
    out.own = true;
    if (delta < -COOLED) {
      // The water is being cooled: a defrost nobody told about, or just after one.
      out.command = this->command_ = 100.0f;
      return out;
    }
    out.optimal = optimal_delta(pump, actual, delta, in.supply, outdoor, efficiency);
    if (!std::isnan(out.optimal) && in.uptime_s - this->since_s_ >= SETTLE_S &&
        in.uptime_s - this->stepped_s_ >= STEP_S) {
      this->stepped_s_ = in.uptime_s;
      float wanted = actual;
      if (std::fabs(delta - out.optimal) > DEADBAND)
        wanted = pump.command(pump.speed(actual) * delta / out.optimal);
      if (driving)
        wanted = std::clamp(wanted, actual - STEP_DOWN, actual + STEP_UP);
      this->command_ = std::clamp(wanted, lowest, 100.0f);
    }
    out.command = this->command_;
    return out;
  }

 protected:
  bool active_{false};
  bool defrosted_{false};
  float command_{0};
  uint32_t since_s_{0};
  uint32_t stepped_s_{0};
};

}  // namespace esphome::charge_pump
