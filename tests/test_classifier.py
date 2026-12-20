#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sys
import os
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "vision")))

# Skip test gracefully if vision module is not yet implemented (TV2 task)
classifier_mod = pytest.importorskip("classifier", reason="Module vision/classifier.py not yet implemented by TV2")
angle_mod = pytest.importorskip("angle", reason="Module vision/angle.py not yet implemented by TV2")

PostureClassifier = classifier_mod.PostureClassifier
calculate_angle_vertical = angle_mod.calculate_angle_vertical

def test_angle_calculation_vertical():
    p_top = (100, 50)
    p_bottom = (100, 150)
    angle = calculate_angle_vertical(p_top, p_bottom)
    assert angle == 0.0

def test_angle_calculation_tilted():
    p_top = (100, 50)
    p_bottom = (150, 100) # dx = 50, dy = 50 -> 45 do
    angle = calculate_angle_vertical(p_top, p_bottom)
    assert round(angle, 1) == 45.0

def test_classifier_labels():
    clf = PostureClassifier(upright_max=15.0, slouching_min=25.0, leaning_min=20.0, window_size=3)
    
    # 10 do -> upright
    label, _ = clf.classify(10.0)
    assert label == "upright"
    
    # None -> unknown
    label, _ = clf.classify(None)
    # Sau 1 lan None, da so van la upright hoac dang cap nhat
    raw = clf.classify_raw(None)
    assert raw == "unknown"


def test_classifier_lateral_vs_forward_distinction():
    clf = PostureClassifier(upright_max=15.0, slouching_min=20.0, leaning_min=20.0, window_size=3)

    # 22 degrees forward flexion -> slouching
    assert clf.classify_raw(22.0, is_lateral=False) == "slouching"

    # 22 degrees lateral tilt -> leaning
    assert clf.classify_raw(22.0, is_lateral=True) == "leaning"

    # 12 degrees -> upright regardless of direction
    assert clf.classify_raw(12.0, is_lateral=False) == "upright"
    assert clf.classify_raw(12.0, is_lateral=True) == "upright"


def test_classifier_direction_matrix_four_cases():
    clf = PostureClassifier(upright_max=15.0, slouching_min=25.0, leaning_min=20.0, window_size=3)

    # 1. Moderate forward flexion (20..24.9 deg) must not be mislabeled as leaning
    assert clf.classify_raw(20.7, is_lateral=False) == "unknown"
    assert clf.classify_raw(24.9, is_lateral=False) == "unknown"

    # 2. Deep forward slouch (>= 25 deg) -> slouching
    assert clf.classify_raw(25.0, is_lateral=False) == "slouching"
    assert clf.classify_raw(36.0, is_lateral=False) == "slouching"

    # 3. Deep backward recline in side view -> is_lateral=True -> leaning
    side_recline_kps = {
        "nose": (215.0, 95.0),
        "right_ear": (195.0, 95.0),
        "right_shoulder": (170.0, 120.0),
        "right_hip": (220.0, 220.0),
    }
    recline_angle = angle_mod.trunk_angle_from_keypoints(side_recline_kps)
    assert recline_angle is not None and recline_angle >= 20.0
    assert angle_mod.is_lateral_lean(side_recline_kps) is True
    assert clf.classify_raw(recline_angle, is_lateral=True) == "leaning"

    # 4. Left/right lateral lean in front view -> is_lateral=True -> leaning
    for sh_l, sh_r in (
        ((120.0, 100.0), (200.0, 138.0)),  # lean right
        ((120.0, 138.0), (200.0, 100.0)),  # lean left
    ):
        front_lean_kps = {
            "nose": (160.0, 75.0),
            "left_ear": (140.0, 70.0),
            "right_ear": (180.0, 70.0),
            "left_shoulder": sh_l,
            "right_shoulder": sh_r,
            "left_hip": (130.0, 220.0),
            "right_hip": (190.0, 220.0),
        }
        assert angle_mod.is_lateral_lean(front_lean_kps) is True
        assert clf.classify_raw(22.0, is_lateral=True) == "leaning"
