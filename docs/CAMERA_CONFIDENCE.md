# Per-camera bounding box display confidence

Edit confidence_policy.camera_box_min_confidence in config/cameras.json:

```json
{
  "confidence_policy": {
    "box_min_confidence": 0.55,
    "event_min_confidence": 0.70,
    "camera_box_min_confidence": {
      "camera1": 0.55,
      "camera2": 0.55,
      "camera3": 0.55,
      "camera4": 0.55,
      "camera5": 0.50,
      "camera6": 0.45
    }
  }
}
```

These are example values. The installed local configuration preserves 0.55 for
all six cameras until the user chooses different values. Keep existing policy
fields when editing; do not replace the entire configuration with this example.
Restart the server after edits. Omit a camera entry to inherit box_min_confidence.
Values are fractions, not percentages, and must be finite numbers between zero
and event_min_confidence. Invalid overrides are rejected on load.

The selected camera threshold applies to dashboard boxes and annotations in new
detection/evidence images. Existing saved images are unchanged. Raw predictions,
model confidence/NMS filtering and event thresholds are not modified. Lowering the
display threshold cannot recover detections already rejected by the model.

GET /api/v1/cameras/{id}/status returns the selected threshold as
confidence_policy.effective_box_min_confidence.
