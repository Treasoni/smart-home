from xml.etree import ElementTree as ET

import httpx2
import pytest

from app import webdav


@pytest.mark.parametrize("path", [
    "https://user:pass@dav.test/videos", "https://dav.test:0/", "file:///videos", "//dav.test/videos",
    "/videos//folder", "/videos/../other", "/videos/%2e%2e/other", "/videos/%2fetc", "/videos/%5Cetc",
    "/videos/name%zz", "/videos/name%ff", "/videos?other", "/videos#other", "/videos\\other", "/videos\n",
])
def test_invalid_path_rejected_before_url_normalization(path):
    with pytest.raises(ValueError):
        webdav._reference(path)


def test_absolute_and_relative_to_origin():
    origin, parts = webdav._reference("https://dav.test:8443/dav/家庭%20电影/")
    assert origin == httpx2.URL("https://dav.test:8443")
    assert parts == ("dav", "家庭 电影")
    assert webdav._reference("/dav/家庭%20电影/") == (None, parts)


@pytest.mark.parametrize("body", [
    '<!DOCTYPE root [<!ENTITY x "boom">]><root>&x;</root>', "<root>" * 13 + "</root>" * 13,
])
def test_dtd_and_deeply_nested_xml_rejected(body):
    with pytest.raises(ValueError):
        ET.fromstring(body, parser=ET.XMLParser(target=webdav._Tree()))
