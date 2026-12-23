#include "tank_controller.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"

namespace esphome::tank_controller {

static const char *const TAG = "tank_controller";
static constexpr uint32_t STALE_MS = 10 * 60 * 1000;
static constexpr uint32_t BOOT_WAIT_MS = 60 * 1000;     // for the first sensor values
static constexpr uint32_t SAVE_MS = 60 * 60 * 1000;     // spare the flash
static constexpr uint32_t CONFIRM_MS = 4 * 60 * 1000;   // the registers reset after 5 min
static constexpr uint16_t REG_START = 1000;
static constexpr uint16_t REG_SETPOINT = 1001;

void Reading::watch(sensor::Sensor *sensor) {
  if (sensor == nullptr)
    return;
  sensor->add_on_state_callback([this](float value) {
    this->value_ = value;
    this->at_ = millis();
  });
}

float Reading::get() const { return millis() - this->at_ < STALE_MS ? this->value_ : NAN; }

void TankController::setup() {
  this->tank_.watch(this->tank_sensor_);
  this->fallback_.watch(this->fallback_sensor_);
  this->supply_.watch(this->supply_sensor_);
  this->outdoor_.watch(this->outdoor_sensor_);
  this->status_.watch(this->status_sensor_);
  this->pref_ = global_preferences->make_preference<Strategy>(fnv1_hash("tank_controller_strategy_v1"), true);
  // Write at once, not up to a minute later: the user is watching.
  this->enable_->add_on_state_callback([this](bool on) {
    ESP_LOGI(TAG, on ? "BMS control on: writes 1000 and 1001 every round" : "BMS control off: writes nothing");
    this->answered_[0] = this->answered_[1] = false;
    this->enabled_at_ = millis();
    this->defer("enable", [this]() { this->update(); });
  });
  Strategy stored;
  if (this->pref_.load(&stored) && stored.sane())
    this->strategy_ = stored;
}

void TankController::apply_strategy_(int start, int step_minutes, const std::vector<float> &targets) {
  if (targets.empty()) {
    this->strategy_.clear();
  } else if (!this->strategy_.set(start, step_minutes, targets)) {
    ESP_LOGW(TAG, "Strategy refused: start %d, step %d min, %u values", start, step_minutes, (unsigned) targets.size());
    return;
  }
  ESP_LOGD(TAG, "Strategy of %u slots", (unsigned) this->strategy_.count);
  this->save_due_ = true;
  this->update();
}

void TankController::write_(uint16_t address, uint16_t value) {
  std::vector<uint16_t> values = {value};
  auto command =
      modbus_controller::ModbusCommandItem::create_write_multiple_command(this->modbus_, address, 1, values);
  auto answered = command.on_data_func;
  const size_t index = address - REG_START;
  command.on_data_func = [this, index, answered](auto type, uint16_t start, std::span<const uint8_t> data) {
    this->confirmed_[index] = millis();
    this->answered_[index] = true;
    this->defer("link", [this]() { this->publish_link_(); });
    if (answered)
      answered(type, start, data);
  };
  this->modbus_->queue_command(std::move(command));
}

void TankController::update() {
  const uint32_t ms = millis();
  if (this->save_due_ && (!this->ever_saved_ || ms - this->saved_at_ >= SAVE_MS)) {
    this->pref_.save(&this->strategy_);
    this->saved_at_ = ms;
    this->ever_saved_ = true;
    this->save_due_ = false;
  }

  Inputs in;
  in.uptime_s = millis_64() / 1000;
  auto now = this->time_->utcnow();
  in.now = now.is_valid() ? now.timestamp : 0;
  in.tank = this->tank_.get();
  if (std::isnan(in.tank))
    in.tank = this->fallback_.get();
  in.supply = this->supply_.get();
  in.outdoor = this->outdoor_.get();
  const float status = this->status_.get();
  in.status = std::isnan(status) ? -1 : static_cast<int>(status);
  if (ms < BOOT_WAIT_MS && in.uptime_s < 60 && (std::isnan(in.tank) || in.status < 0))
    return;  // the registers live for 5 minutes: time to read first

  if (this->mild_->has_state())
    this->limits_.mild = this->mild_->state;
  if (this->cold_->has_state())
    this->limits_.cold = this->cold_->state;
  if (this->maximum_->has_state())
    this->limits_.maximum = this->maximum_->state;
  if (this->adjust_ != nullptr && this->adjust_->has_state())
    this->limits_.adjust = this->adjust_->state;

  const Output out = this->rules_.step(in, this->limits_, this->strategy_);

  const Command cmd = command(out, in.status);
  if (this->enable_->state) {
    const auto setpoint = static_cast<uint16_t>(std::lround(cmd.setpoint * this->scale_));
    ESP_LOGI(TAG, "Writes 1000 = %d, 1001 = %u (%.1f °C)", cmd.start, setpoint, cmd.setpoint);
    this->write_(REG_SETPOINT, setpoint);
    this->write_(REG_START, cmd.start ? 1 : 0);
  }

  if (this->target_sensor_ != nullptr)
    this->target_sensor_->publish_state(out.target);
  if (this->setpoint_sensor_ != nullptr)
    this->setpoint_sensor_->publish_state(cmd.setpoint);
  if (this->run_sensor_ != nullptr)
    this->run_sensor_->publish_state(out.run);
  this->publish_link_();
  if (this->hours_sensor_ != nullptr) {
    const bool valid = in.now > 0 && this->strategy_.count > 0;
    const float left = valid ? (this->strategy_.end() - in.now) / 3600.0f : 0.0f;
    this->hours_sensor_->publish_state(std::max(left, 0.0f));
  }
  if (this->reason_sensor_ != nullptr) {
    const char *text = "";
    switch (out.reason) {
      case Reason::PLAN:
        text = "plan";
        break;
      case Reason::REST:
        text = "rest";
        break;
      case Reason::RULES:
        text = "rules";
        break;
      case Reason::NO_SENSOR:
        text = "no_sensor";
        break;
      case Reason::TOO_HOT:
        text = "too_hot";
        break;
    }
    if (!this->announced_ || this->reason_sensor_->state != text)
      this->reason_sensor_->publish_state(text);
    this->announced_ = true;
  }
}

void TankController::publish_link_() {
  const uint32_t ms = millis();
  bool ok = this->enable_->state;
  for (int i = 0; i < 2; i++)
    ok = ok && this->answered_[i] && ms - this->confirmed_[i] < CONFIRM_MS;
  if (this->confirmed_sensor_ != nullptr)
    this->confirmed_sensor_->publish_state(ok);
  const char *text = "off";
  if (ok) {
    text = "answered";
  } else if (this->enable_->state) {
    const bool waited = ms - this->enabled_at_ >= 2 * this->get_update_interval();
    text = waited ? "no_answer" : "waiting";
    if (waited)
      ESP_LOGW(TAG, "The EcoLogic does not answer the writes to 1000 and 1001");
  }
  if (this->link_sensor_ != nullptr && this->link_ != text) {
    this->link_sensor_->publish_state(text);
    this->link_ = text;  // the sensor itself may hold a translation
  }
}

void TankController::dump_config() {
  ESP_LOGCONFIG(TAG,
                "Tank controller:\n"
                "  Start below: %.1f, stop above: %.1f, supply above: %.1f\n"
                "  Setpoint scale: %.0f\n"
                "  Stored strategy: %u slots",
                this->limits_.start_below, this->limits_.stop_above, this->limits_.supply_above, this->scale_,
                (unsigned) this->strategy_.count);
}

}  // namespace esphome::tank_controller
