#pragma once
#include "esphome/components/number/number.h"
#include "esphome/components/output/float_output.h"
#include "esphome/components/sensor/sensor.h"
#include "esphome/components/switch/switch.h"
#include "esphome/core/component.h"
#include "esphome/core/hal.h"
#include "model.h"

namespace esphome::charge_pump {

class ChargePump : public PollingComponent {
 public:
  void setup() override;
  void update() override;
  void dump_config() override;
  void on_shutdown() override { this->release_(); }
  float get_setup_priority() const override { return setup_priority::LATE; }

  void set_enable(switch_::Switch *s) { this->enable_ = s; }
  void set_status(sensor::Sensor *s) { this->status_ = s; }
  void set_command(sensor::Sensor *s) { this->command_ = s; }
  void set_wire(sensor::Sensor *s) { this->wire_ = s; }
  void set_supply(sensor::Sensor *s) { this->supply_ = s; }
  void set_return(sensor::Sensor *s) { this->return_ = s; }
  void set_outdoor(sensor::Sensor *s) { this->outdoor_ = s; }
  void set_slowest(number::Number *n) { this->slowest_ = n; }
  void set_max_power(number::Number *n) { this->max_power_ = n; }
  void set_max_flow(number::Number *n) { this->max_flow_ = n; }
  void set_lowest_command(float v) { this->lowest_ = v; }
  void set_efficiency(float v) { this->efficiency_ = v; }
  void set_pwm(output::FloatOutput *o) { this->pwm_ = o; }
  void set_relay(output::BinaryOutput *o) { this->relay_ = o; }
  void set_command_sensor(sensor::Sensor *s) { this->command_sensor_ = s; }
  void set_optimal_sensor(sensor::Sensor *s) { this->optimal_sensor_ = s; }

 protected:
  void release_();

  switch_::Switch *enable_{nullptr};
  sensor::Sensor *status_{nullptr}, *command_{nullptr}, *supply_{nullptr}, *return_{nullptr}, *outdoor_{nullptr};
  sensor::Sensor *wire_{nullptr};
  number::Number *slowest_{nullptr}, *max_power_{nullptr}, *max_flow_{nullptr};
  output::FloatOutput *pwm_{nullptr};
  output::BinaryOutput *relay_{nullptr};
  sensor::Sensor *command_sensor_{nullptr}, *optimal_sensor_{nullptr};
  Control control_;
  Pump pump_;
  float lowest_{30};
  float efficiency_{0.42f};
  uint32_t heard_at_{0};
  bool heard_{false};
  bool driving_{false};
};

}  // namespace esphome::charge_pump
