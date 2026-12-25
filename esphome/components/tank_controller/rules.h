#pragma once
// When the heat pump charges the tank, and how hot. Plain C++ without ESPHome,
// so the rules are tested on a computer (tests/esphome).
//
// The controller must always have an answer: under BMS control the EcoLogic S
// stops the heat pump with an alarm when the registers are not refreshed. So
// everything from outside (strategy, clock, sensors) may be missing, and each
// has a rule for that.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>

namespace esphome::tank_controller {

static constexpr int MAX_SLOTS = 72;
static constexpr float MILD_OUTDOOR = 6.0f;    // from here up the tank may be coolest
static constexpr float COLD_OUTDOOR = -18.0f;  // from here down the "cold" floor holds
static constexpr float HARD_MAX = 60.0f;       // never asked of the tank, whatever is set
static constexpr float HARD_MIN = 30.0f;
static constexpr float SUPPLY_LIMIT = 63.0f;  // supply this hot: stop at once
static constexpr float STORE_START = 1.0f;    // a raised target starts a charge this far below
static constexpr uint32_t MIN_RUN_S = 15 * 60;
static constexpr uint32_t MIN_OFF_S = 10 * 60;

static constexpr int STATUS_WAITING = 2;  // 0 to 2: off, but free to start
static constexpr int STATUS_HEATING = 3;
static constexpr int STATUS_DEFROST = 4;

enum class Reason : uint8_t { PLAN, REST, RULES, NO_SENSOR, TOO_HOT };

struct Limits {
  float mild{48.0f};        // lowest tank temperature at +6 °C outdoors and warmer
  float cold{53.0f};        // lowest at -18 °C and colder; linear in between
  float adjust{0.0f};       // the user's shift of the whole line between them
  float maximum{53.0f};     // the strategy may not go above this
  float start_below{4.0f};  // charge again this far below the target
  float stop_above{1.0f};
  float supply_above{4.0f};  // the supply must be this much warmer than the tank
};

// Charge temperatures by time, sent by Home Assistant. Plain data: kept in flash.
struct Strategy {
  int64_t start{0};       // unix time of the first slot
  uint32_t step_s{3600};  // length of a slot
  uint32_t count{0};
  int16_t tenths[MAX_SLOTS]{};  // 0: rest (only the lowest temperature is kept)

  // Returns false, and changes nothing, unless every value makes sense.
  bool set(int64_t new_start, int step_minutes, const std::vector<float> &targets) {
    if (new_start < 1600000000 || step_minutes < 15 || step_minutes > 240)
      return false;
    if (targets.empty() || targets.size() > MAX_SLOTS)
      return false;
    for (float t : targets) {
      if (!(t == 0.0f || (t >= HARD_MIN && t <= HARD_MAX)))  // also refuses NaN
        return false;
    }
    this->start = new_start;
    this->step_s = step_minutes * 60;
    this->count = targets.size();
    for (size_t i = 0; i < targets.size(); i++)
      this->tenths[i] = static_cast<int16_t>(std::lround(targets[i] * 10));
    return true;
  }
  void clear() { this->count = 0; }
  // Read from flash: may be anything.
  bool sane() const { return this->count <= MAX_SLOTS && this->step_s >= 900 && this->step_s <= 14400; }
  int64_t end() const { return this->start + int64_t(this->step_s) * this->count; }
  // Target now in °C, 0 for rest, NaN when the strategy does not cover `now`.
  float at(int64_t now) const {
    if (this->count == 0 || now < this->start || now >= this->end())
      return NAN;
    return this->tenths[(now - this->start) / this->step_s] / 10.0f;
  }
};

struct Inputs {
  uint32_t uptime_s{0};
  int64_t now{0};  // unix time, 0 when the clock is not set
  float tank{NAN};
  float supply{NAN};
  float outdoor{NAN};
  int status{-1};  // the heat pump's own status code
};

struct Output {
  bool run{false};
  float target{0};    // tank
  float setpoint{0};  // supply
  Reason reason{Reason::RULES};
};

inline float lowest(const Limits &l, float outdoor) {
  // Without an outdoor temperature assume it is cold: costs a little, never freezes.
  float share = 1.0f;
  if (!std::isnan(outdoor))
    share = std::clamp((MILD_OUTDOOR - outdoor) / (MILD_OUTDOOR - COLD_OUTDOOR), 0.0f, 1.0f);
  return std::clamp(l.mild + share * (std::max(l.cold, l.mild) - l.mild) + l.adjust, HARD_MIN, HARD_MAX);
}

// Highest compressor speed for register 1002. High speed costs COP, so it follows what the
// house needs: `mild` at 0 °C and warmer, and a little more for each degree below. When that
// is not enough the tank falls behind, and the limit rises step by step up to `full`.
static constexpr float SPEED_LIMIT_FROM = 0.0f;
static constexpr float SPEED_PER_DEGREE = 2.5f;
static constexpr float SPEED_STEP = 5.0f;
static constexpr uint32_t SPEED_WATCH_S = 20 * 60;
static constexpr float SPEED_WARMING = 1.0f;  // °C in that time: the speed is enough
static constexpr float SPEED_FAST = 2.0f;     // more than enough

// The heat pump goes to 50 RPS when it starts. With a lower limit it does not start at all,
// and gives no alarm (measured 2026-12-24 with 30 and 35). So a start goes before every limit.
static constexpr float START_SPEED = 50.0f;
static constexpr uint32_t START_S = 5 * 60;

inline float speed_limit(float outdoor, float mild, float full, int steps_behind = 0) {
  if (std::isnan(full))
    return NAN;
  if (std::isnan(outdoor) || std::isnan(mild) || mild >= full)
    return full;
  const float cold = std::max(SPEED_LIMIT_FROM - outdoor, 0.0f);
  return std::min(mild + SPEED_PER_DEGREE * cold + SPEED_STEP * steps_behind, full);
}

// What to write to the EcoLogic S. A written stop also stops the charge pump, and with
// it the frost protection: below +2 °C outdoors water must move through the outdoor
// unit. So a stop is only written until the compressor stands still. After that the
// heat pump is allowed to run, but with a setpoint far below the tank.
static constexpr float REST_SETPOINT = 30.0f;

struct Command {
  bool start{false};
  float setpoint{0};
};

inline Command command(const Output &out, int status) {
  if (out.run)
    return {true, out.setpoint};
  const bool running = status == STATUS_HEATING || status == STATUS_DEFROST;
  return {!running && status >= 0 && out.reason != Reason::TOO_HOT, REST_SETPOINT};
}

class Rules {
 public:
  Output step(const Inputs &in, const Limits &l, const Strategy &s) {
    if (in.status != STATUS_HEATING) {
      this->heating_ = false;
    } else if (!this->heating_) {
      this->heating_ = true;
      // After a restart of the ESP it is not a start of the heat pump.
      this->heating_s_ = this->started_ ? in.uptime_s : in.uptime_s - START_S;
    }
    this->starting_ = !this->heating_ || in.uptime_s - this->heating_s_ < START_S;
    if (!this->started_) {
      // After a restart carry on with what the heat pump is doing.
      this->started_ = true;
      this->run_ = in.status == STATUS_HEATING || in.status == STATUS_DEFROST;
      this->changed_s_ = in.uptime_s;
      this->free_ = true;  // it is not known how long it has been so
    }
    Output out;
    const float low = lowest(l, in.outdoor);
    const float high = std::clamp(std::max(l.maximum, low), HARD_MIN, HARD_MAX);
    const float planned = in.now > 0 ? s.at(in.now) : NAN;
    out.target = low;
    out.reason = Reason::RULES;
    if (planned == 0.0f) {
      out.reason = Reason::REST;
    } else if (!std::isnan(planned)) {
      out.target = std::clamp(planned, low, high);
      out.reason = Reason::PLAN;
    }

    if (in.supply >= SUPPLY_LIMIT) {
      this->switch_(false, in.uptime_s);
      out.reason = Reason::TOO_HOT;
    } else if (std::isnan(in.tank)) {
      // Blind: run, and let the heat pump itself keep the supply at the setpoint.
      out.target = low;
      out.reason = Reason::NO_SENSOR;
      if (this->may_start_(in.uptime_s))
        this->switch_(true, in.uptime_s);
    } else if (this->run_) {
      if (in.tank >= out.target + l.stop_above && in.status != STATUS_DEFROST && this->may_stop_(in.uptime_s))
        this->switch_(false, in.uptime_s);
    } else {
      const bool raised = out.target > this->last_target_ + 0.05f;
      this->store_ = (this->store_ || raised) && out.target > low + 0.05f;
      const float below = this->store_ ? STORE_START : l.start_below;
      if (in.tank <= out.target - below && this->may_start_(in.uptime_s))
        this->switch_(true, in.uptime_s);
    }
    this->finish_(in, out.target, low, l);
    this->follow_(in, out.target, l);
    this->last_target_ = out.target;
    out.run = this->run_;
    out.setpoint = std::min(out.target + l.supply_above, SUPPLY_LIMIT - 1.0f);
    return out;
  }

  // How many times the speed limit has been raised because the tank stays cold.
  int steps_behind() const { return this->steps_behind_; }

  // The compressor stands still, defrosts, or has not heated for long since then.
  bool starting() const { return this->starting_; }

 protected:
  // The EcoLogic S ends a charge itself when the supply gets 5 °C over the setpoint, as after
  // a defrost. A tank that is warm enough then rests. Asking on would start it again within
  // minutes, and look like a heat pump that does not start. A cold tank, a block or an alarm
  // still asks for heat.
  void finish_(const Inputs &in, float target, float low, const Limits &l) {
    if (in.status < 0)
      return;  // not known
    const bool runs = in.status == STATUS_HEATING || in.status == STATUS_DEFROST;
    const bool stopped = this->ran_ && !runs && in.status <= STATUS_WAITING;
    this->ran_ = runs;
    const float below = target > low + 0.05f ? STORE_START : l.start_below;
    if (stopped && this->run_ && in.tank > target - below)  // false for NaN
      this->switch_(false, in.uptime_s);
  }
  // Balance the speed with what the house takes. A tank that stays in its lower half and does
  // not get warmer needs more: tap water comes before COP. One that warms fast needs less.
  // One step at a time, never below the limit without steps, and none when the tank is
  // nearly warm or the charge stops. A defrost or a compressor that stands still says
  // nothing about the speed, so the watch starts over after it.
  void follow_(const Inputs &in, float target, const Limits &l) {
    const float half = target - l.start_below / 2;
    if (!this->run_ || std::isnan(in.tank) || in.tank >= target - 1.0f) {
      this->steps_behind_ = 0;
      this->watching_ = false;
    } else if (in.status != STATUS_HEATING) {
      this->watching_ = false;
    } else if (!this->watching_) {
      this->watching_ = true;
      this->settled_ = false;
      this->watch_s_ = in.uptime_s;
      this->watch_tank_ = in.tank;
    } else if (in.uptime_s - this->watch_s_ >= SPEED_WATCH_S) {
      const float warmed = in.tank - this->watch_tank_;
      // The first period only lets the temperatures settle.
      if (this->settled_ && warmed > SPEED_FAST) {
        this->steps_behind_ = std::max(this->steps_behind_ - 1, 0);
      } else if (this->settled_ && warmed < SPEED_WARMING && this->watch_tank_ < half && in.tank < half) {
        this->steps_behind_++;
      }
      this->settled_ = true;
      this->watch_s_ = in.uptime_s;
      this->watch_tank_ = in.tank;
    }
  }
  bool may_start_(uint32_t now) const { return this->free_ || now - this->changed_s_ >= MIN_OFF_S; }
  bool may_stop_(uint32_t now) const { return this->free_ || now - this->changed_s_ >= MIN_RUN_S; }
  void switch_(bool run, uint32_t now) {
    if (this->run_ == run)
      return;
    this->run_ = run;
    this->changed_s_ = now;
    this->free_ = false;
    this->store_ = false;
  }

  bool started_{false};
  bool run_{false};
  bool free_{false};
  bool store_{false};
  float last_target_{1000.0f};
  uint32_t changed_s_{0};
  bool ran_{false};
  bool heating_{false};
  bool starting_{true};
  uint32_t heating_s_{0};
  bool watching_{false};
  bool settled_{false};
  uint32_t watch_s_{0};
  float watch_tank_{0};
  int steps_behind_{0};
};

}  // namespace esphome::tank_controller
