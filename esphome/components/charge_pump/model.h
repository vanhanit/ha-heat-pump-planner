#pragma once
// How fast the charge pump should run. Plain C++ without ESPHome, tested on a
// computer (tests/esphome). Needs nothing from Home Assistant.
//
// More flow lowers the supply temperature and saves compressor electricity, but
// the pump itself then uses more. The pump is described by measured points, not by
// a formula: valves and a distorted control signal make the flow far from
// proportional to the command.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>

namespace esphome::charge_pump {

static constexpr float KELVIN = 273.15f;
static constexpr float WATER = 4.12f / 60.0f;  // kW per l/min and °C
static constexpr float MIN_OPTIMAL = 2.0f;  // smaller is within the error of the sensors
static constexpr float MAX_OPTIMAL = 10.0f;
static constexpr float DEADBAND = 0.3f;   // °C
static constexpr float STEP_UP = 10.0f;   // %-points per step
static constexpr float STEP_DOWN = 3.0f;  // slower: too little flow is the worse mistake
static constexpr uint32_t STEP_S = 30;    // the return needs time to answer
static constexpr float FULL = 95.0f;      // a command this high is a defrost
static constexpr float COOLED = 0.5f;     // °C the supply is under the return
static constexpr uint32_t SETTLE_S = 60;  // after a start or a defrost

struct Point {
  float command;  // % asked for
  float flow;     // l/min
  float power;    // W
};

struct Pump {
  std::vector<Point> curve;  // at least two, all values rising

  float max_flow() const { return this->curve.back().flow; }
  float flow(float command) const {
    return this->between_(command, &Point::command, &Point::flow);
  }
  float command(float flow) const { return this->between_(flow, &Point::flow, &Point::command); }
  // Power rises as a power of the flow, so the line is straight on a log scale.
  float power(float flow) const {
    const auto &p = this->curve;
    if (std::isnan(flow))
      return NAN;
    if (flow <= p.front().flow)
      return p.front().power;
    size_t i = 1;
    while (i + 1 < p.size() && flow > p[i].flow)
      i++;
    const float share = std::log(flow / p[i - 1].flow) / std::log(p[i].flow / p[i - 1].flow);
    return p[i - 1].power * std::pow(p[i].power / p[i - 1].power, std::min(share, 1.0f));
  }

 protected:
  float between_(float x, float Point::*from, float Point::*to) const {
    const auto &p = this->curve;
    if (std::isnan(x))
      return NAN;
    if (x <= p.front().*from)
      return p.front().*to;
    for (size_t i = 1; i < p.size(); i++) {
      if (x <= p[i].*from)
        return p[i - 1].*to + (p[i].*to - p[i - 1].*to) * (x - p[i - 1].*from) / (p[i].*from - p[i - 1].*from);
    }
    return p.back().*to;
  }
};

// The cheapest temperature difference for the same heat. `per_degree`: extra W the
// compressor uses for each °C the difference grows.
inline float best_delta(const Pump &pump, float flow, float delta, float per_degree) {
  if (!(flow > 0) || !(delta >= 1) || !(per_degree > 0))
    return NAN;
  float best = MAX_OPTIMAL, lowest = INFINITY;
  for (int i = 0; i <= 10 * (MAX_OPTIMAL - MIN_OPTIMAL); i++) {
    const float d = MIN_OPTIMAL + i / 10.0f;
    const float needed = flow * delta / d;
    if (needed > pump.max_flow())
      continue;
    const float cost = per_degree * d + pump.power(needed);
    if (cost < lowest) {
      lowest = cost;
      best = d;
    }
  }
  return best;
}

inline float optimal_delta(const Pump &pump, float command, float delta, float supply, float outdoor,
                           float efficiency) {
  const float lift = std::max(supply - outdoor, 10.0f);
  const float flow = pump.flow(command);
  const float electricity = 1000 * WATER * flow * delta * lift / (efficiency * (supply + KELVIN));
  if (!(electricity > 50))
    return NAN;
  return best_delta(pump, flow, delta, electricity * (1 / lift - 1 / (supply + KELVIN)));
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
        wanted = pump.command(pump.flow(actual) * delta / out.optimal);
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
