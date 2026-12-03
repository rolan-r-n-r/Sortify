"""Regression tests for T-3.1 unified categorization and pattern matching."""

from pathlib import Path
from PIL import Image, PngImagePlugin
import pytest

from core.categorization import FileCategorizationAI
from core.config_manager import ConfigManager
from core.file_operations import FileOperations
from core.image_analyzer import ImageAnalyzer


@pytest.mark.parametrize(
    "filename,expected",
    [
        # False-positive regression cases
        ("walmart_receipt.jpg", "images/jpg"),
        ("water_drop.jpg", "images/jpg"),
        ("design_mockup.png", "images/png"),
        ("digital_card.png", "images/png"),
        ("python_tutorial.mp4", "videos/movies"),
        ("egypt_trip.jpg", "images/jpg"),
        ("sdcard_photo.jpg", "images/jpg"),
        ("standard_logo.png", "images/png"),
        # True positive social / AI / screenshot cases
        ("IMG-20260101-WA0001.jpg", "images/whatsapp"),
        ("VID-20260101-WA0002.mp4", "videos/whatsapp"),
        ("whatsapp_image_1.jpg", "images/whatsapp"),
        ("ig_story_01.png", "images/instagram"),
        ("yt_clip_01.mp4", "videos/youtube"),
        ("gpt4_portrait.png", "ai_images/chatgpt"),
        ("chatgpt_illustration.jpg", "ai_images/chatgpt"),
        ("sd_landscape.png", "ai_images/stable_diffusion"),
        ("mj_concept_art.webp", "ai_images/midjourney"),
        ("Screenshot 2026-01-01.png", "images/screenshots"),
    ],
)
def test_categorization_boundary_patterns(tmp_path, filename, expected):
    target = tmp_path / filename
    target.write_bytes(b"")

    cat = FileCategorizationAI(nlp=None)
    assert cat.categorize_file(target) == expected

    file_ops = FileOperations(
        base_path=tmp_path,
        folder_name="Organized",
        dry_run=True,
        allowed_dirs=[tmp_path],
    )
    assert file_ops.categorize_file(target) == expected


def test_image_analyzer_no_1024_false_positive_and_reads_sd_metadata(tmp_path):
    plain_icon = tmp_path / "app_icon.png"
    Image.new("RGB", (1024, 1024), color="blue").save(plain_icon)

    analyzer = ImageAnalyzer()
    assert analyzer._detect_ai_source(plain_icon) is None

    cat = FileCategorizationAI(nlp=None, image_analyzer=analyzer)
    assert cat.categorize_file(plain_icon) == "images/png"

    sd_img = tmp_path / "render_output.png"
    pnginfo = PngImagePlugin.PngInfo()
    pnginfo.add_text("parameters", "a castle on a hill\nSteps: 20, Sampler: Euler a")
    Image.new("RGB", (512, 512), color="red").save(sd_img, pnginfo=pnginfo)

    assert analyzer._detect_ai_source(sd_img) == "stable_diffusion"
    assert cat.categorize_file(sd_img) == "ai_images/stable_diffusion"


def test_image_analyzer_social_media_boundaries():
    analyzer = ImageAnalyzer()
    assert analyzer.is_whatsapp_media("walmart.jpg") is False
    assert analyzer.is_whatsapp_media("IMG-20260101-WA0001.jpg") is True
    assert analyzer.is_instagram_media("design_v2.png") is False
    assert analyzer.is_instagram_media("ig_post.png") is True
    assert analyzer.is_youtube_media("python_course.mp4") is False
    assert analyzer.is_youtube_media("yt_video.mp4") is True


def test_file_operations_honors_custom_config_categories(tmp_path):
    cfg = ConfigManager()
    categories = cfg.get_categories()
    categories["Finance"] = {
        "invoices": {"extensions": [".inv"], "patterns": ["invoice"]},
    }
    cfg.save_categories(categories)

    custom_ext_file = tmp_path / "q1.inv"
    custom_ext_file.write_text("custom", encoding="utf-8")
    custom_pat_file = tmp_path / "acme_invoice_2026.pdf"
    custom_pat_file.write_bytes(b"%PDF-1.4")
    standard_pdf = tmp_path / "notes.pdf"
    standard_pdf.write_bytes(b"%PDF-1.4")

    file_ops = FileOperations(
        base_path=tmp_path,
        folder_name="Organized",
        dry_run=True,
        allowed_dirs=[tmp_path],
        config_manager=cfg,
    )
    assert file_ops.categorize_file(custom_ext_file) == "Finance/invoices"
    assert file_ops.categorize_file(custom_pat_file) == "Finance/invoices"
    # Untouched default extension keeps canonical lowercase category
    assert file_ops.categorize_file(standard_pdf) == "documents/pdf"
