from cronicl.site.markdown import images_in, render_markdown


def test_an_image_from_media_gets_the_way_up_to_the_site_root():
    assert '<img src="media/a%20b.jpg" alt="x"' in render_markdown("![x](media/a%20b.jpg)")
    assert '<img src="../../media/a%20b.jpg" alt="x"' in render_markdown("![x](media/a%20b.jpg)", root="../../")


def test_any_other_image_is_its_alt_text():
    for src in ("https://x.example/a.png", "//x.example/a.png", "/media/a.jpg", "../a.jpg", "media/../a.jpg", "media/a.txt", "data:image/png;base64,AA=="):
        assert render_markdown(f"![alt](<{src}>)") == "<p>alt</p>\n", src


def test_blank_text_renders_nothing():
    assert render_markdown("") == render_markdown("  \n") == ""


def test_images_in_lists_the_files_a_text_would_load():
    text = "![a](media/one.jpg) text ![b](https://x.example/b.png)\n\n- ![c](media/sub/two.png) ![d](media/one.jpg)"
    assert images_in(text) == {"one.jpg", "sub/two.png"}
    assert images_in("") == images_in("no images") == set()
