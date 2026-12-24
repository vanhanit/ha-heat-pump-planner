#pragma once
#include "esphome/components/binary_sensor/binary_sensor.h"
#include "esphome/components/modbus_controller/modbus_controller.h"
#include "esphome/components/number/number.h"
#include "esphome/components/sensor/sensor.h"
#include "esphome/components/switch/switch.h"
#include "esphome/components/text_sensor/text_sensor.h"
#include "esphome/components/time/real_time_clock.h"
#include "esphome/core/component.h"
#include "esphome/core/hal.h"
#include "esphome/core/preferences.h"
#include "rules.h"

namespace esphome::tank_controller {

static constexpr uint32_t BOOT_WAIT_MS = 60 * 1000;  // for the first sensor values

// A sensor's value, NaN once it has not reported for a while. A Modbus sensor
// keeps its last state for ever when the bus is silent.
class Reading {
 public:
  void watch(sensor::Sensor *sensor);
  float get() const;

 protected:
  float value_{NAN};
  uint32_t at_{0};
};

class TankController : public PollingComponent {
 public:
  void setup() override;
  void update() override;
  void dump_config() override;
  // After the switches and numbers have restored their states.
  float get_setup_priority() const override { return setup_priority::LATE; }

  void set_modbus(modbus_controller::ModbusController *modbus) { this->modbus_ = modbus; }
  void set_time(time::RealTimeClock *time) { this->time_ = time; }
  void set_enable(switch_::Switch *enable) { this->enable_ = enable; }
  void set_tank(sensor::Sensor *s) { this->tank_sensor_ = s; }
  void set_tank_fallback(sensor::Sensor *s) { this->fallback_sensor_ = s; }
  void set_supply(sensor::Sensor *s) { this->supply_sensor_ = s; }
  void set_outdoor(sensor::Sensor *s) { this->outdoor_sensor_ = s; }
  void set_status(sensor::Sensor *s) { this->status_sensor_ = s; }
  void set_minimum_mild(number::Number *n) { this->mild_ = n; }
  void set_minimum_cold(number::Number *n) { this->cold_ = n; }
  void set_adjust(number::Number *n) { this->adjust_ = n; }
  void set_maximum(number::Number *n) { this->maximum_ = n; }
  void set_start_below(float v) { this->limits_.start_below = v; }
  void set_stop_above(float v) { this->limits_.stop_above = v; }
  void set_supply_above(float v) { this->limits_.supply_above = v; }
  void set_setpoint_scale(float v) { this->scale_ = v; }
  void set_target_sensor(sensor::Sensor *s) { this->target_sensor_ = s; }
  void set_setpoint_sensor(sensor::Sensor *s) { this->setpoint_sensor_ = s; }
  void set_strategy_hours_sensor(sensor::Sensor *s) { this->hours_sensor_ = s; }
  void set_run_sensor(binary_sensor::BinarySensor *s) { this->run_sensor_ = s; }
  void set_confirmed_sensor(binary_sensor::BinarySensor *s) { this->confirmed_sensor_ = s; }
  void set_link_sensor(text_sensor::TextSensor *s) { this->link_sensor_ = s; }
  void set_reason_sensor(text_sensor::TextSensor *s) { this->reason_sensor_ = s; }

  // Called from the api action. An empty list clears the strategy.
  template<typename T> void set_strategy(int start, int step_minutes, const T &targets) {
    this->apply_strategy_(start, step_minutes, std::vector<float>(targets.begin(), targets.end()));
  }

  // Highest compressor speed now, for the YAML that writes register 1002. NaN right after
  // a restart: the register keeps its value for 5 minutes, and `full` would be a speed peak.
  float speed_limit(float mild, float full) const {
    if (millis() < BOOT_WAIT_MS && millis_64() < BOOT_WAIT_MS && std::isnan(this->outdoor_.get()))
      return NAN;
    const float limit = tank_controller::speed_limit(this->outdoor_.get(), mild, full, this->rules_.steps_behind());
    return this->rules_.starting() && limit < START_SPEED ? START_SPEED : limit;  // NaN stays NaN
  }

 protected:
  void apply_strategy_(int start, int step_minutes, const std::vector<float> &targets);
  void write_(uint16_t address, uint16_t value);
  void publish_link_();

  modbus_controller::ModbusController *modbus_{nullptr};
  time::RealTimeClock *time_{nullptr};
  switch_::Switch *enable_{nullptr};
  sensor::Sensor *tank_sensor_{nullptr}, *fallback_sensor_{nullptr}, *supply_sensor_{nullptr};
  sensor::Sensor *outdoor_sensor_{nullptr}, *status_sensor_{nullptr};
  Reading tank_, fallback_, supply_, outdoor_, status_;
  number::Number *mild_{nullptr}, *cold_{nullptr}, *maximum_{nullptr}, *adjust_{nullptr};
  sensor::Sensor *target_sensor_{nullptr}, *setpoint_sensor_{nullptr}, *hours_sensor_{nullptr};
  binary_sensor::BinarySensor *run_sensor_{nullptr}, *confirmed_sensor_{nullptr};
  text_sensor::TextSensor *reason_sensor_{nullptr}, *link_sensor_{nullptr};

  Limits limits_;
  Strategy strategy_;
  Rules rules_;
  ESPPreferenceObject pref_;
  float scale_{10.0f};
  uint32_t saved_at_{0};
  bool save_due_{false};
  bool ever_saved_{false};
  uint32_t confirmed_[2]{};  // millis of the last answered write of each register
  bool answered_[2]{};
  bool announced_{false};
  std::string link_;
  uint32_t enabled_at_{0};
};

}  // namespace esphome::tank_controller
