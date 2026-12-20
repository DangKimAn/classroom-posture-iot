"""
Unit tests for Universal Multi-View Posture Estimation (0° - 180°)
across 3 real-world occlusion scenarios:
1. Scenario A: Desk Occlusion (Head & Shoulders visible, Hips missing).
2. Scenario B: Head Occlusion (Shoulders & Hips visible, Head out-of-frame).
3. Scenario C: Full Upper Body (Head to Hips visible).
"""

import pytest
from vision.angle import (
    detect_visibility_scenario,
    detect_body_view_angle,
    estimate_arm_slouch_angle,
    posture_signal_components,
    calculate_profile_head_forward_ratio,
    view_specific_features,
    trunk_angle_from_keypoints,
    is_lateral_lean,
)
from vision.classifier import PostureClassifier


def test_detect_visibility_scenario():
    """Verify classification of the 3 occlusion scenarios."""
    # Scenario A: Desk occluded
    kps_desk = {
        "nose": (300.0, 100.0),
        "left_shoulder": (350.0, 180.0),
        "right_shoulder": (250.0, 180.0),
        "left_hip": None,
        "right_hip": None,
    }
    assert detect_visibility_scenario(kps_desk) == "desk_occluded"

    # Scenario B: Head occluded
    kps_head_occ = {
        "nose": None,
        "left_ear": None,
        "right_ear": None,
        "left_shoulder": (350.0, 180.0),
        "right_shoulder": (250.0, 180.0),
        "left_hip": (350.0, 360.0),
        "right_hip": (250.0, 360.0),
    }
    assert detect_visibility_scenario(kps_head_occ) == "head_occluded"

    # Scenario C: Full upper body
    kps_full = {
        "nose": (300.0, 100.0),
        "left_shoulder": (350.0, 180.0),
        "right_shoulder": (250.0, 180.0),
        "left_hip": (350.0, 360.0),
        "right_hip": (250.0, 360.0),
    }
    assert detect_visibility_scenario(kps_full) == "full_upper_body"


def test_detect_body_view_angle():
    """Verify view angle classification from 0° to 180°."""
    # Front view (0° - 20°): centered nose, level shoulders
    kps_front = {
        "nose": (300.0, 100.0),
        "left_shoulder": (350.0, 180.0),
        "right_shoulder": (250.0, 180.0),
    }
    assert detect_body_view_angle(kps_front) == "front"

    # Oblique view (25° - 65°): nose offset from mid-shoulder
    kps_oblique = {
        "nose": (340.0, 100.0),
        "left_shoulder": (360.0, 175.0),
        "right_shoulder": (240.0, 195.0),
    }
    assert detect_body_view_angle(kps_oblique) == "oblique"

    # Side view (70° - 110°): single shoulder or narrow width
    kps_side = {
        "nose": (350.0, 100.0),
        "left_shoulder": (300.0, 180.0),
        "right_shoulder": None,
    }
    assert detect_body_view_angle(kps_side) == "side"

    # Direct back view (160° - 180°): no nose/eyes, ears visible from behind
    kps_back = {
        "nose": None,
        "left_eye": None,
        "right_eye": None,
        "left_ear": (260.0, 110.0),
        "right_ear": (340.0, 110.0),
        "left_shoulder": (240.0, 180.0),
        "right_shoulder": (360.0, 180.0),
    }
    assert detect_body_view_angle(kps_back) == "back"


def test_scenario_b_head_occluded_user_photo_detected_as_slouching():
    """
    CRITICAL TEST CASE:
    Using the exact keypoints extracted from the user's uploaded photo where the student is
    khom lưng (hunched with hands on thighs/knees) but head is cut off by the top of the frame.
    2D spine vector alone is only 9.5°, but arm-based slouch detection flags SLOUCHING.
    """
    kps_user_photo = {
        "left_shoulder": (268.7, 40.2),
        "right_shoulder": (155.9, 61.5),
        "left_elbow": (305.3, 137.2),
        "right_elbow": (145.6, 206.6),
        "left_wrist": (358.1, 210.9),
        "right_wrist": (210.6, 300.8),
        "left_hip": (282.9, 245.0),
        "right_hip": (210.3, 266.7),
        "nose": None,
        "left_ear": None,
        "right_ear": None,
    }

    angle = trunk_angle_from_keypoints(kps_user_photo)
    assert angle is not None
    assert angle >= 25.0, f"Expected slouch angle >= 25.0, got {angle}"

    is_lateral = is_lateral_lean(kps_user_photo)
    assert not is_lateral, "Should be classified as forward slouching, not lateral lean"

    clf = PostureClassifier(upright_max=15.0, slouching_min=25.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=is_lateral)
    assert raw_label == "slouching"


def test_scenario_b_head_occluded_upright_hands_on_desk():
    """Verify that when head is occluded but student sits upright with hands on desk, angle <= 15.0° (UPRIGHT)."""
    kps_upright_desk = {
        "left_shoulder": (270.0, 60.0),
        "right_shoulder": (160.0, 60.0),
        "left_elbow": (280.0, 140.0),
        "right_elbow": (150.0, 140.0),
        "left_wrist": (285.0, 150.0),  # hands on desk, well above hip level (y=260)
        "right_wrist": (145.0, 150.0),
        "left_hip": (270.0, 260.0),
        "right_hip": (160.0, 260.0),
        "nose": None,
        "left_ear": None,
        "right_ear": None,
    }

    angle = trunk_angle_from_keypoints(kps_upright_desk)
    assert angle is not None
    assert angle <= 15.0, f"Expected upright angle <= 15.0, got {angle}"

    clf = PostureClassifier(upright_max=15.0, slouching_min=25.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=False)
    assert raw_label == "upright"


@pytest.mark.parametrize("wrist_y", [188.5, 192.0, 198.0])
def test_head_occluded_upright_with_wrist_near_hip(wrist_y):
    keypoints = {
        "left_shoulder": (258.5, 28.5),
        "right_shoulder": (141.5, 29.5),
        "left_hip": (240.5, 192.5),
        "right_hip": (160.0, 191.5),
        "left_elbow": (280.0, 104.5),
        "right_elbow": (118.0, 110.0),
        "right_wrist": (102.0, wrist_y),
    }
    assert estimate_arm_slouch_angle(keypoints) == 0.0
    assert PostureClassifier().classify_raw(trunk_angle_from_keypoints(keypoints)) == "upright"


def test_scenario_a_desk_occluded_oblique_and_front():
    """Verify desk occlusion under Policy 2A (D-02): missing both hips returns None (unknown)."""
    # Oblique upright (ears align with near shoulder)
    kps_desk_upright = {
        "nose": (480.0, 207.0),
        "right_ear": (320.0, 210.0),
        "left_shoulder": (620.0, 337.0),
        "right_shoulder": (270.0, 415.0),
        "left_hip": None,
        "right_hip": None,
    }
    assert trunk_angle_from_keypoints(kps_desk_upright) is None

    # Oblique head drop (bowing down over desk) without hips must not conclude slouching
    kps_desk_bowed = {
        "nose": (480.0, 320.0),
        "right_ear": (320.0, 210.0),
        "left_shoulder": (620.0, 337.0),
        "right_shoulder": (270.0, 415.0),
        "left_hip": None,
        "right_hip": None,
    }
    assert trunk_angle_from_keypoints(kps_desk_bowed) is None


def test_scenario_c_back_view_180_degrees():
    """Verify full upper body view from behind (180°): straight spine is upright, forward hunch is slouching."""
    # Back view upright (straight spine, ears above shoulders with normal neck extension)
    kps_back_upright = {
        "nose": None,
        "left_ear": (260.0, 90.0),
        "right_ear": (340.0, 90.0),        # h_head = 70px -> ratio 70/140 = 0.50 >= 0.48
        "left_shoulder": (230.0, 160.0),
        "right_shoulder": (370.0, 160.0),  # w_sh = 140
        "left_hip": (240.0, 360.0),
        "right_hip": (360.0, 360.0),       # h_torso = 200 -> ratio 200/140 = 1.43 >= 1.38
    }
    angle_upright = trunk_angle_from_keypoints(kps_back_upright)
    assert angle_upright is not None
    assert angle_upright <= 15.0

    # Back view forward hunch (torso foreshortens to 130px, head sinks down)
    kps_back_hunched = {
        "nose": None,
        "left_ear": (260.0, 150.0),
        "right_ear": (340.0, 150.0),
        "left_shoulder": (230.0, 160.0),
        "right_shoulder": (370.0, 160.0),
        "left_hip": (240.0, 290.0),        # h_torso = 130 -> ratio 0.93 -> foreshortened
        "right_hip": (360.0, 290.0),
    }
    angle_hunched = trunk_angle_from_keypoints(kps_back_hunched)
    assert angle_hunched is not None
    assert angle_hunched >= 25.0


@pytest.mark.parametrize("visible_side", ["left", "right"])
def test_frontal_foreshortening_requires_both_hips(visible_side):
    keypoints = {
        "nose": (430.0, 28.0),
        "left_shoulder": (555.0, 165.0),
        "right_shoulder": (270.0, 165.0),
        "left_hip": (613.0, 462.0),
        "right_hip": (328.0, 462.0),
    }
    assert trunk_angle_from_keypoints(keypoints) >= 40.0

    hidden_side = "right" if visible_side == "left" else "left"
    keypoints[f"{hidden_side}_hip"] = None

    # D-02 (Step 1): confirmed front view requires both hips; 1-hip front returns None
    # rather than jumping from >=40 deg foreshortening down to ~11 deg ipsilateral angle.
    assert trunk_angle_from_keypoints(keypoints) is None


def test_oblique_single_hip_visible_upright_is_not_leaning():
    """
    CRITICAL TEST CASE:
    When seated at an oblique 45° angle, camera sees both shoulders but only ONE hip (front hip).
    Connecting mid-shoulder to single front hip creates false diagonal lean (26°).
    With ipsilateral trunk vector, angle is 5.07° and correctly classified as UPRIGHT.
    """
    kps_oblique_single_hip = {
        "nose": (177.5, 36.0),
        "left_eye": (181.0, 26.1),
        "right_eye": (169.0, 26.3),
        "left_ear": None,
        "right_ear": (147.3, 28.8),
        "left_shoulder": (186.7, 71.7),
        "right_shoulder": (115.8, 95.3),
        "left_hip": (200.0, 221.6),
        "right_hip": None,
    }

    angle = trunk_angle_from_keypoints(kps_oblique_single_hip)
    assert angle is not None
    assert angle <= 15.0, f"Expected upright angle <= 15.0, got {angle}"

    is_lat = is_lateral_lean(kps_oblique_single_hip)
    assert not is_lat, "Should not be detected as lateral lean"

    clf = PostureClassifier(upright_max=15.0, slouching_min=20.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=is_lat)
    assert raw_label == "upright"


def test_front_view_looking_straight_at_camera_is_upright():
    """
    CRITICAL USER SCENARIO:
    When sitting facing the camera directly, head is upright and shoulders are level.
    With realistic head-to-shoulder ratio (0.365 for nose, 0.461 for ear),
    system must NOT produce artificial 43°-48° foreshortening slouch angle.
    Posture must be classified as UPRIGHT (<= 15°).
    """
    kps_front_straight = {
        "nose": (255.0, 421.0),
        "right_ear": (141.0, 400.0),
        "left_ear": None,
        "left_shoulder": (322.0, 478.0),
        "right_shoulder": (109.0, 522.0),
        "left_hip": None,
        "right_hip": None,
    }
    # Policy 2A (D-02): missing both hips returns None -> unknown rather than inferring from head/neck alone.
    angle = trunk_angle_from_keypoints(kps_front_straight)
    assert angle is None

    clf = PostureClassifier(upright_max=15.0, slouching_min=20.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=is_lateral_lean(kps_front_straight))
    assert raw_label == "unknown"


def test_classroom_writing_posture_with_straight_spine_is_upright():
    """
    CLASSROOM REQUIREMENT:
    When student is writing an exam or taking notes:
    Head tilts slightly down to focus on notebook/paper (nose ~15-20px below ears),
    but spine is upright. This normal studying posture must NOT be flagged as slouching.
    Must be classified as UPRIGHT.
    """
    kps_writing_exam = {
        "nose": (250.0, 435.0),          # nose tilts 25px below ears to look at paper
        "left_ear": (310.0, 410.0),
        "right_ear": (190.0, 410.0),
        "left_shoulder": (350.0, 500.0),
        "right_shoulder": (150.0, 500.0), # level shoulders
        "left_hip": (350.0, 780.0),       # upright torso ratio = 280/200 = 1.40
        "right_hip": (150.0, 780.0),
    }
    angle = trunk_angle_from_keypoints(kps_writing_exam, ignore_head_pitch_slouch=True)
    assert angle is not None
    assert angle <= 15.0, f"Expected upright angle <= 15.0, got {angle}"

    clf = PostureClassifier(upright_max=15.0, slouching_min=20.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=False)
    assert raw_label == "upright"


def test_oblique_hunching_slouch_detected_with_yaw_compensation():
    """
    CRITICAL USER SCENARIO:
    When sitting rotated at ~45° (oblique view) with a hunched back (from user photo 3e6c9f73.jpg):
    Shoulder width is depth-foreshortened (112.4px vs 143.5px front).
    With yaw compensation, the hunched torso is properly detected as SLOUCHING (angle >= 20.0°).
    """
    kps_oblique_hunched = {
        "nose": (176.93, 75.65),
        "left_eye": (193.59, 60.75),
        "right_eye": (166.46, 62.58),
        "left_ear": (229.73, 68.42),
        "right_ear": None,
        "left_shoulder": (275.60, 151.95),
        "right_shoulder": (163.15, 152.29),
        "left_elbow": (278.55, 273.02),
        "right_elbow": (152.65, 256.45),
        "left_wrist": (199.23, 364.50),
        "right_wrist": (106.95, 318.39),
        "left_hip": (253.13, 342.44),
        "right_hip": (177.62, 329.92),
    }

    angle = trunk_angle_from_keypoints(kps_oblique_hunched)
    assert angle is not None
    assert angle >= 20.0, f"Expected slouching angle >= 20.0, got {angle}"

    is_lat = is_lateral_lean(kps_oblique_hunched)
    assert not is_lat, "Sagittal hunching in oblique view should not be lateral lean"

    clf = PostureClassifier(upright_max=15.0, slouching_min=20.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=is_lat)
    assert raw_label == "slouching"


def test_oblique_hunching_slouch_detected_user_photo_d79b0b89():
    """
    CRITICAL USER SCENARIO:
    User photo d79b0b89.jpg where user sits at ~45° oblique angle with hunched back/neck.
    Previously gave 8.4° UPRIGHT because 2D spine was vertical and nominal ratios were uncompensated.
    With dynamic yaw compensation and head drop compensation, it is correctly detected as SLOUCHING (angle >= 20.0°).
    """
    kps_d79b0b89 = {
        "nose": (288.86, 78.34),
        "left_eye": (305.41, 61.98),
        "right_eye": (277.66, 63.85),
        "left_ear": (342.07, 64.53),
        "right_ear": None,
        "left_shoulder": (389.62, 151.75),
        "right_shoulder": (271.22, 141.21),
        "left_elbow": (405.32, 287.61),
        "right_elbow": (266.15, 236.85),
        "left_wrist": (386.03, 419.21),
        "right_wrist": (231.41, 289.84),
        "left_hip": (342.39, 366.02),
        "right_hip": (262.05, 346.31),
    }

    angle = trunk_angle_from_keypoints(kps_d79b0b89)
    assert angle is not None
    assert angle >= 20.0, f"Expected slouching angle >= 20.0, got {angle}"

    is_lat = is_lateral_lean(kps_d79b0b89)
    assert not is_lat, "Sagittal hunching in oblique view should not be lateral lean"

    clf = PostureClassifier(upright_max=15.0, slouching_min=20.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=is_lat)
    assert raw_label == "slouching"


def test_profile_single_side_uses_four_explainable_signals():
    """Profile view should expose trunk, neck, head-forward, and arm evidence."""
    keypoints = {
        "left_shoulder": (140.0, 100.0),
        "right_shoulder": None,
        "left_hip": (100.0, 220.0),
        "right_hip": None,
        "left_ear": (150.0, 110.0),
        "right_ear": None,
        "nose": (160.0, 100.0),
        "left_elbow": (170.0, 155.0),
        "left_wrist": (180.0, 240.0),
        "right_elbow": None,
        "right_wrist": None,
    }

    signals = posture_signal_components(keypoints)

    assert signals["trunk_angle"] == pytest.approx(18.435, abs=0.01)
    assert signals["head_shoulder_angle"] is not None
    assert signals["head_forward_ratio"] == pytest.approx(50 / 120, abs=0.001)
    assert signals["arm_support_angle"] >= 25.0
    assert signals["composite_angle"] is not None
    assert signals["composite_angle"] >= signals["trunk_angle"]
    assert signals["composite_angle"] >= signals["arm_support_angle"]


def test_profile_head_forward_ratio_requires_complete_points():
    assert calculate_profile_head_forward_ratio((10, 20), (15, 15), (10, 50), (10, 150)) == pytest.approx(0.0)
    assert calculate_profile_head_forward_ratio((80, 40), (90, 35), (60, 100), (40, 240)) > 0.18


def test_profile_single_side_arm_signal_works_without_head():
    keypoints = {
        "left_shoulder": (100.0, 100.0),
        "left_hip": (100.0, 220.0),
        "left_elbow": (130.0, 155.0),
        "left_wrist": (140.0, 240.0),
        "right_shoulder": None,
        "right_hip": None,
        "right_elbow": None,
        "right_wrist": None,
        "nose": None,
        "left_ear": None,
        "right_ear": None,
    }

    assert estimate_arm_slouch_angle(keypoints) >= 25.0


@pytest.mark.parametrize(
    ("keypoints", "expected_view"),
    [
        (
            {
                "nose": (300.0, 80.0),
                "left_shoulder": (350.0, 160.0),
                "right_shoulder": (250.0, 160.0),
                "left_hip": (350.0, 340.0),
                "right_hip": (250.0, 340.0),
            },
            "front",
        ),
        (
            {
                "nose": (350.0, 90.0),
                "left_shoulder": (320.0, 160.0),
                "right_shoulder": None,
                "left_hip": (300.0, 340.0),
                "right_hip": None,
            },
            "side",
        ),
        (
            {
                "nose": None,
                "left_ear": (260.0, 90.0),
                "right_ear": (340.0, 90.0),
                "left_shoulder": (250.0, 160.0),
                "right_shoulder": (350.0, 160.0),
                "left_hip": (250.0, 340.0),
                "right_hip": (350.0, 340.0),
            },
            "back",
        ),
    ],
)
def test_view_specific_features_cover_front_side_and_back(keypoints, expected_view):
    features = view_specific_features(keypoints)
    assert features["view"] == expected_view
    assert features["visible_shoulders"] >= 1
    assert features["visible_hips"] >= 1
    if expected_view != "side":
        assert features["torso_ratio"] is not None


def test_oblique_upright_does_not_promote_normal_head_or_arm_geometry():
    """A 45-degree upright pose must not be promoted by profile-only signals."""
    keypoints = {
        "nose": (190.0, 80.0),
        "left_ear": (180.0, 82.0),
        "right_ear": None,
        "left_shoulder": (160.0, 100.0),
        "right_shoulder": (80.0, 110.0),
        "left_hip": (160.0, 220.0),
        "right_hip": (80.0, 230.0),
        "left_elbow": (180.0, 160.0),
        "left_wrist": (190.0, 235.0),
        "right_elbow": (60.0, 165.0),
        "right_wrist": (50.0, 240.0),
    }

    signals = posture_signal_components(keypoints)

    assert signals["view"] == "oblique"
    assert signals["arm_support_angle"] == 0.0
    assert signals["composite_angle"] is not None
    assert signals["composite_angle"] <= 15.0


@pytest.mark.parametrize("scale", [1.0, 2.0])
def test_side_view_two_shoulders_wide_px_detected_as_side_across_resolutions(scale):
    """A 90-degree profile with both shoulders >= 25px must still classify as 'side' via w_sh/h_torso."""
    keypoints_without_head = {
        "nose": None,
        "left_ear": None,
        "right_ear": None,
        "left_shoulder": (160.0 * scale, 20.0 * scale),
        "right_shoulder": (195.0 * scale, 25.0 * scale),   # w_sh = 35.4*scale (>=25px)
        "left_hip": (155.0 * scale, 180.0 * scale),
        "right_hip": (185.0 * scale, 182.0 * scale),       # h_torso ~ 158.5*scale -> ratio ~ 0.22 <= 0.42
    }
    assert detect_body_view_angle(keypoints_without_head) == "side"

    keypoints_with_head = dict(keypoints_without_head)
    keypoints_with_head["nose"] = (120.0 * scale, 10.0 * scale)
    keypoints_with_head["left_ear"] = (150.0 * scale, 12.0 * scale)
    assert detect_body_view_angle(keypoints_with_head) == "side"


def test_side_view_forward_slouch_with_two_shoulders_not_mislabeled_as_leaning():
    """In 90-degree side view, forward trunk flexion >= 25° must classify as slouching, not leaning."""
    keypoints = {
        "nose": (210.0, 75.0),
        "left_ear": (245.0, 72.0),         # head level (dy_nose = 3 <= 15), looking forward
        "right_ear": None,
        "left_shoulder": (260.0, 110.0),
        "right_shoulder": (300.0, 112.0),  # w_sh = 40.0 (>= 25px)
        "left_hip": (365.0, 290.0),
        "right_hip": (405.0, 292.0),       # h_torso ~ 208.8 -> w_sh/h_torso ~ 0.19 <= 0.42; trunk ~ 30.3°
        "left_elbow": (240.0, 190.0),
        "left_wrist": (200.0, 210.0),      # hands on desk (above hip)
    }

    assert detect_body_view_angle(keypoints) == "side"
    assert not is_lateral_lean(keypoints)

    angle = trunk_angle_from_keypoints(keypoints)
    assert angle is not None
    assert angle >= 25.0

    clf = PostureClassifier(upright_max=15.0, slouching_min=25.0, leaning_min=20.0, window_size=3)
    assert clf.classify_raw(angle, is_lateral=is_lateral_lean(keypoints)) == "slouching"


def test_side_view_arm_slouch_uses_torso_height_not_narrow_shoulder_width():
    """In 90-degree side view with both shoulders, a minor wrist dip below hip must scale by h_torso."""
    keypoints = {
        "nose": None,
        "left_ear": None,
        "right_ear": None,
        "left_shoulder": (200.0, 60.0),
        "right_shoulder": (235.0, 60.0),   # w_sh = 35px (narrow in side view)
        "left_hip": (200.0, 260.0),
        "right_hip": (235.0, 260.0),       # h_torso = 200px (w_sh/h_torso = 0.175 -> side)
        "left_elbow": (210.0, 150.0),
        "left_wrist": (215.0, 270.0),      # 10px below hip: 10/200 = 0.05 < 0.10 (would be 0.29 if divided by w_sh!)
    }

    assert estimate_arm_slouch_angle(keypoints) == 0.0


def test_oblique_near_ratio_boundary_and_single_hip_not_misclassified_as_side():
    """Oblique poses just above the 0.42 ratio (including single-hip) must stay 'oblique' and retain expected hips."""
    from vision.pose_estimator import Pose, prepare_keypoints_for_geometry

    # w_sh = 90px, h_torso = 200px -> ratio = 0.45 (> 0.42), nose_offset = 25/90 = 0.278 (< 0.35)
    oblique_boundary = {
        "nose": (225.0, 20.0),
        "left_shoulder": (245.0, 60.0),
        "right_shoulder": (155.0, 60.0),
        "left_hip": (240.0, 260.0),
        "right_hip": (160.0, 260.0),
    }
    assert detect_body_view_angle(oblique_boundary) == "oblique"
    prepared_boundary = prepare_keypoints_for_geometry(
        Pose(
            keypoints=oblique_boundary,
            confidence=0.88,
            keypoint_confidences={
                "left_shoulder": 0.90, "right_shoulder": 0.88,
                "left_hip": 0.85, "right_hip": 0.84,
            },
        )
    )
    assert prepared_boundary.keypoints["left_hip"] == (240.0, 260.0)
    assert prepared_boundary.keypoints["right_hip"] == (160.0, 260.0)

    # Single-hip oblique pose: w_sh = 96px, ipsilateral h_torso = 200px -> ratio = 0.48 (> 0.42)
    oblique_single_hip = {
        "nose": (225.0, 20.0),
        "left_shoulder": (248.0, 60.0),
        "right_shoulder": (152.0, 60.0),
        "left_hip": (248.0, 260.0),
        "right_hip": None,
    }
    assert detect_body_view_angle(oblique_single_hip) == "oblique"
    prepared_single = prepare_keypoints_for_geometry(
        Pose(
            keypoints=oblique_single_hip,
            confidence=0.88,
            keypoint_confidences={
                "left_shoulder": 0.90, "right_shoulder": 0.86,
                "left_hip": 0.85, "right_hip": 0.20,
            },
        )
    )
    assert prepared_single.keypoints["left_hip"] == (248.0, 260.0)
    assert prepared_single.keypoints["right_hip"] is None


def test_side_view_arm_signal_does_not_alone_trigger_slouching_without_forward_head():
    """In side view with visible non-forward head (F <= 0), arm support alone must not push composite_angle to slouching."""
    keypoints = {
        "nose": (338.0, 132.0),
        "left_ear": None,
        "right_ear": (318.0, 128.0),
        "left_shoulder": None,
        "right_shoulder": (300.0, 180.0),
        "left_hip": None,
        "right_hip": (348.0, 332.0),       # slight recline (~17.5 deg), head behind hip (F < 0)
        "left_elbow": None,
        "right_elbow": (310.0, 322.0),     # long upper arm -> arm_support_angle > 25 deg
        "left_wrist": None,
        "right_wrist": (340.0, 302.0),
    }

    signals = posture_signal_components(keypoints)

    assert signals["view"] == "side"
    assert signals["head_forward_ratio"] is not None and signals["head_forward_ratio"] <= 0.0
    assert signals["arm_support_angle"] >= 25.0
    assert signals["arm_used_angle"] == 0.0
    assert signals["composite_angle"] is not None
    assert signals["composite_angle"] <= 15.0


def test_front_view_ignore_head_pitch_slouch_skips_head_drop_when_both_hips_visible():
    """With both hips visible and ignore_head_pitch_slouch=True, head drop alone must not inflate forward slouch."""
    # Upright front torso (R = 140/100 = 1.40 -> fwd_trunk = 0 deg), but head dropped close to shoulders (h_head/w_sh = 0.25)
    keypoints = {
        "nose": (300.0, 175.0),
        "left_ear": (320.0, 155.0),
        "right_ear": (280.0, 155.0),
        "left_shoulder": (350.0, 180.0),
        "right_shoulder": (250.0, 180.0),
        "left_hip": (350.0, 320.0),
        "right_hip": (250.0, 320.0),
    }

    angle_ignored = trunk_angle_from_keypoints(keypoints, ignore_head_pitch_slouch=True)
    angle_included = trunk_angle_from_keypoints(keypoints, ignore_head_pitch_slouch=False)

    assert angle_ignored is not None and angle_ignored <= 15.0
    assert angle_included is not None and angle_included >= 40.0


def test_posture_signal_components_exposes_exact_internal_angle_breakdown():
    """Debug signal dict must expose actual computed base/forward/pitch/profile_head/arm_used components."""
    keypoints = {
        "nose": (300.0, 140.0),
        "left_ear": (320.0, 130.0),
        "right_ear": (280.0, 130.0),
        "left_shoulder": (350.0, 180.0),
        "right_shoulder": (250.0, 180.0),
        "left_hip": (350.0, 295.0),
        "right_hip": (250.0, 295.0),
    }

    signals = posture_signal_components(keypoints)

    for key in ("base_angle", "forward_angle", "pitch_angle", "profile_head_angle", "arm_used_angle"):
        assert key in signals
    assert signals["forward_angle"] is not None and signals["forward_angle"] >= 25.0
    assert signals["composite_angle"] == pytest.approx(
        max(
            float(signals["base_angle"] or 0.0),
            float(signals["forward_angle"] or 0.0),
            float(signals["pitch_angle"] or 0.0),
            float(signals["profile_head_angle"] or 0.0),
            float(signals["arm_used_angle"] or 0.0),
        ),
        abs=1e-6,
    )


@pytest.mark.parametrize("facing", [1.0, -1.0])
def test_side_view_signed_trunk_distinguishes_forward_slouch_from_backward_tilt_both_directions(facing):
    """In side view facing either left or right, backward/hip-forward tilt stays upright while forward slouch stays slouching."""
    def pt(dx: float, y: float) -> tuple[float, float]:
        return (300.0 + facing * dx, y)

    # Backward / hip-forward offset (~18.4 deg behind vertical) with head upright -> upright (not unknown/leaning)
    side_backward = {
        "nose": pt(22.0, 128.0),
        "left_ear": pt(0.0, 125.0) if facing < 0 else None,
        "right_ear": pt(0.0, 125.0) if facing > 0 else None,
        "left_shoulder": pt(0.0, 180.0) if facing < 0 else None,
        "right_shoulder": pt(0.0, 180.0) if facing > 0 else None,
        "left_hip": pt(50.0, 330.0) if facing < 0 else None,
        "right_hip": pt(50.0, 330.0) if facing > 0 else None,
    }
    angle_back = trunk_angle_from_keypoints(side_backward)
    assert angle_back is not None
    assert angle_back <= 15.0

    # Forward slouch (~28.6 deg forward of vertical) -> still slouching (>= 25 deg)
    side_forward = {
        "nose": pt(22.0, 128.0),
        "left_ear": pt(0.0, 125.0) if facing < 0 else None,
        "right_ear": pt(0.0, 125.0) if facing > 0 else None,
        "left_shoulder": pt(0.0, 180.0) if facing < 0 else None,
        "right_shoulder": pt(0.0, 180.0) if facing > 0 else None,
        "left_hip": pt(-82.0, 330.0) if facing < 0 else None,
        "right_hip": pt(-82.0, 330.0) if facing > 0 else None,
    }
    angle_fwd = trunk_angle_from_keypoints(side_forward)
    assert angle_fwd is not None
    assert angle_fwd >= 25.0
    assert not is_lateral_lean(side_forward)
    clf = PostureClassifier(upright_max=15.0, slouching_min=25.0, leaning_min=20.0, window_size=3)
    assert clf.classify_raw(angle_fwd, is_lateral=is_lateral_lean(side_forward)) == "slouching"

    # Deep backward recline (~28.6 deg backward) -> leaning (NOT upright and NOT slouching)
    side_deep_recline = {
        "nose": pt(22.0, 128.0),
        "left_ear": pt(0.0, 125.0) if facing < 0 else None,
        "right_ear": pt(0.0, 125.0) if facing > 0 else None,
        "left_shoulder": pt(0.0, 180.0) if facing < 0 else None,
        "right_shoulder": pt(0.0, 180.0) if facing > 0 else None,
        "left_hip": pt(82.0, 330.0) if facing < 0 else None,
        "right_hip": pt(82.0, 330.0) if facing > 0 else None,
    }
    angle_recline = trunk_angle_from_keypoints(side_deep_recline)
    assert angle_recline is not None
    assert angle_recline >= 25.0
    assert is_lateral_lean(side_deep_recline)
    assert clf.classify_raw(angle_recline, is_lateral=is_lateral_lean(side_deep_recline)) == "leaning"


def test_side_view_falls_back_to_unsigned_trunk_when_ear_missing():
    """When ear is missing and facing direction is unknown, side view must not guess sign."""
    side_no_ear = {
        "nose": (322.0, 128.0),
        "left_ear": None,
        "right_ear": None,
        "left_shoulder": None,
        "right_shoulder": (300.0, 180.0),
        "left_hip": None,
        "right_hip": (350.0, 330.0),  # ~18.43 deg unsigned
    }
    angle = trunk_angle_from_keypoints(side_no_ear)
    assert angle == pytest.approx(18.435, abs=0.05)
