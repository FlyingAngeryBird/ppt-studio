#!/usr/bin/env python3
"""Regression tests for visual-review canvas and blank-page detection."""
from __future__ import annotations

import io
import unittest

from PIL import Image

from visual_review import is_all_background, parse_slide_canvas


class VisualReviewTests(unittest.TestCase):
    @staticmethod
    def png(image: Image.Image) -> bytes:
        target = io.BytesIO()
        image.save(target, format='PNG')
        return target.getvalue()

    def test_blank_detection_uses_shared_quantized_rgb_bucket(self):
        image = Image.new('RGB', (10, 10), (31, 47, 63))
        image.putpixel((1, 1), (20, 40, 60))
        self.assertTrue(is_all_background(self.png(image)))
        image.putpixel((2, 2), (60, 40, 60))
        self.assertTrue(is_all_background(self.png(image)))
        image.putpixel((3, 3), (20, 70, 60))
        self.assertFalse(is_all_background(self.png(image)))

    def test_fractional_view_box_keeps_its_exact_canvas_and_full_raster(self):
        canvas = parse_slide_canvas('<svg viewBox="0 0 320.5 180.25"/>', '01.svg')
        self.assertEqual(canvas['view_box'], [0, 0, 320.5, 180.25])
        self.assertEqual((canvas['png_width'], canvas['png_height']), (321, 181))
