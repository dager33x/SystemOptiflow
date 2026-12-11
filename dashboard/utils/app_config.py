# utils/app_config.py

# Global settings dictionary - shared across the application
# This is a simple in-memory configuration. 
# In a full production app, you might save this to a database or file.

SETTINGS = {
    # Detection Settings
    "enable_detection": True,      # Run the AI model?
    "show_bounding_boxes": True,   # Draw boxes around cars?
    "show_confidence": True,       # Show how sure the AI is (e.g. 95%)?
    "ai_throttle_seconds": 0.2,    # Optimize inference throttle (default 0.2 = ~5 FPS logic)
    "enable_video_enhancement": False, # Apply Unsharp mask (expensive on CPU)
    "vehicle_confidence": 0.30,     # Pretrained normal vehicles; tracking bridges brief misses
    "yolo_image_size": 640,        # Letterbox size; use 416 for lower CPU cost
    "traffic_image_size": 416,    # Fast vehicle + emergency models on each fresh frame
    "specialist_image_size": 640, # opti-model.pt emergency vehicle and accident inference
    "accident_image_size": 416,   # Lower-cadence specialist results, separate from vehicle boxes
    "specialist_interval_seconds": 0.35, # Retain repeated evidence during brief impact/rollover scenes
    "video_decode_threads": 1,    # Bound FFmpeg's per-video CPU use with four feeds
    "yolo_fusion_iou": 0.55,       # Overlap needed to merge dual-model boxes
    "yolo_emergency_confidence": 0.35,
    "emergency_confirmation_confidence": 0.35,
    "emergency_confirmation_min_frames": 1,
    "emergency_confirmation_hold_seconds": 0.0,
    "enable_automatic_incident_logging": True, # Log each detected accident with duplicate suppression
    "emergency_model_file": "opti-model.pt", # Emergency labels only; never normal vehicle boxes
    "enable_motion_incident_alerts": False, # Legacy motion heuristic; use trained model for alerts
    "enable_collision_motion_detection": False, # Motion alone cannot classify an accident
    "incident_min_confidence": 0.65, # Higher threshold for incident tracks than traffic counting
    "incident_stop_seconds": 2.0,   # Sustained stop AFTER an observed approach/contact
    "accident_model_file": "opti-model.pt", # Accident-only callers use the same specialist checkpoint
    "accident_model_confidence": 0.35, # Preserve candidates before temporal filtering
    "accident_preview_confidence": 0.60,
    "accident_confirmation_confidence": 0.60, # At least one strong observation
    "accident_continuation_confidence": 0.50, # Matching followup may be less confident
    "accident_model_hold_seconds": 0.25, # Brief impacts need not persist for two seconds
    "accident_model_min_frames": 2,
    "accident_model_max_gap": 10.0, # Four CPU cameras can take 7-8 seconds per round
    "accident_model_immediate_confidence": 0.80, # Strong brief impacts need not survive another camera round
    "accident_strong_confidence": None, # No shortcut around temporal confirmation
    "accident_stationary_fraction": None, # Moving impacts are valid model predictions
    "accident_require_vehicle_context": False, # Specialist does not depend on regular vehicle detections
    
    # Camera / Display Settings
    "show_simulation_text": True,  # Show "SIMULATION" text overlay?
    "dark_mode_cam": False,        # Invert colors (just for fun/demo)?
    "enable_sim_events": True,     # Enable random Accidents/Violations simulation
    
    # Notification Settings
    "enable_notifications": True,  # Enable UI notifications?
    
    # Lane Camera Sources (Options: "Simulated", "Camera 0", "Camera 1", "Camera 2", "Camera 3")
    "camera_source_north": "Off", # Same as first lane (usually working)
    "camera_source_south": "Off",
    "camera_source_east": "Off",
    "camera_source_west": "Off",
}
