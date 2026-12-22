#include "charge_pump.h"
#include "esphome/core/log.h"

namespace esphome::charge_pump {

static const char *const TAG = "charge_pump";
static constexpr uint32_t STALE_MS = 45 * 1000;  // no status: could be a defrost

void ChargePump::release_() {
  // The relay at rest connects the heat pump's own signal to the pump.
  if (this->relay_ != nullptr)
    this->relay_->turn_off();
  this->driving_ = false;
}

void ChargePump::setup() {
  this->release_();
  if (this->wire_ != nullptr) {
    this->wire_->add_on_state_callback([this](float percent) {
      if (percent >= FULL)
        this->update();
    });
  }
  this->status_->add_on_state_callback([this](float) {
    this->heard_at_ = millis();
    this->heard_ = true;
    this->update();  // a defrost must not wait for the next round
  });
}

void ChargePump::update() {
  this->pump_.slowest = this->slowest_->state;
  this->pump_.max_power = this->max_power_->state;
  this->pump_.max_flow = this->max_flow_->state;

  Inputs in;
  in.uptime_s = millis_64() / 1000;
  const bool fresh = this->heard_ && millis() - this->heard_at_ < STALE_MS;
  in.heating = fresh && this->status_->state == 3.0f;
  in.command = this->command_->state;
  if (this->wire_ != nullptr)
    in.wire = this->wire_->state;
  in.supply = this->supply_->state;
  in.back = this->return_->state;
  in.outdoor = this->outdoor_->state;
  const Output out = this->control_.step(in, this->pump_, this->lowest_, this->efficiency_, this->driving_);

  const bool drive = out.own && this->enable_->state && this->pwm_ != nullptr && this->relay_ != nullptr;
  if (drive) {
    // iPWM1 (heating): 5 % is full speed, 85 % the slowest.
    this->pwm_->set_level(std::clamp(100.0f - out.command, 0.0f, 85.0f) / 100.0f);
    this->relay_->turn_on();
    this->driving_ = true;
  } else if (this->driving_) {
    this->release_();
  }
  if (this->command_sensor_ != nullptr && !std::isnan(out.command))
    this->command_sensor_->publish_state(out.command);
  if (this->optimal_sensor_ != nullptr)
    this->optimal_sensor_->publish_state(out.optimal);
}

void ChargePump::dump_config() {
  ESP_LOGCONFIG(TAG, "Charge pump: lowest %.0f %%, %s", this->lowest_,
                this->pwm_ != nullptr && this->relay_ != nullptr ? "drives the pump" : "calculates only");
}

}  // namespace esphome::charge_pump
