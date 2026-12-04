import re

import pytest

from fastapi_commercial_app.config import settings


def create_posts(client, user, count):
    ids = []
    for i in range(count):
        response = client.post(
            "/api/posts",
            json={"title": f"Post {i}", "content": f"Content {i}"},
            headers=user["headers"],
        )
        assert response.status_code == 201, response.text
        ids.append(response.json()["id"])
    return ids


def get_page(client, **params):
    response = client.get("/api/posts", params=params)
    assert response.status_code == 200, response.text
    return response.json()


# ------------------------------------------------------------------- API


def test_empty_database(client):
    data = get_page(client)
    assert data == {"posts": [], "total": 0, "skip": 0, "limit": settings.posts_per_page, "has_more": False}


def test_response_shape(client, alice):
    create_posts(client, alice, 1)
    data = get_page(client)

    assert set(data) == {"posts", "total", "skip", "limit", "has_more"}
    post = data["posts"][0]
    assert set(post) >= {"id", "title", "content", "user_id", "date_posted", "author"}
    assert post["author"]["username"] == "alice"
    assert "email" not in post["author"]


def test_default_limit_is_posts_per_page(client, alice):
    create_posts(client, alice, settings.posts_per_page + 3)
    data = get_page(client)

    assert settings.posts_per_page == 10
    assert len(data["posts"]) == settings.posts_per_page
    assert data["limit"] == settings.posts_per_page
    assert data["total"] == settings.posts_per_page + 3
    assert data["has_more"] is True


def test_newest_first(client, alice):
    ids = create_posts(client, alice, 5)
    data = get_page(client)
    assert [p["id"] for p in data["posts"]] == list(reversed(ids))


def test_walking_all_pages_returns_every_post_once_in_order(client, alice, bob):
    ids = create_posts(client, alice, 7) + create_posts(client, bob, 6)

    seen, skip = [], 0
    while True:
        data = get_page(client, skip=skip, limit=4)
        seen += [p["id"] for p in data["posts"]]
        skip += len(data["posts"])
        if not data["has_more"]:
            break

    assert seen == list(reversed(ids))
    assert len(seen) == len(set(seen)) == 13


@pytest.mark.parametrize(
    "skip,limit,expected_count,expected_has_more",
    [
        (0, 5, 5, True),
        (5, 5, 5, True),
        (10, 5, 2, False),  # last partial page
        (7, 5, 5, False),  # page ends exactly on the last post
        (12, 5, 0, False),  # past the end
        (100, 5, 0, False),
        (0, 12, 12, False),  # exactly everything
        (0, 100, 12, False),
    ],
)
def test_skip_limit_and_has_more(client, alice, skip, limit, expected_count, expected_has_more):
    create_posts(client, alice, 12)
    data = get_page(client, skip=skip, limit=limit)

    assert len(data["posts"]) == expected_count
    assert data["has_more"] is expected_has_more
    assert data["total"] == 12
    assert data["skip"] == skip
    assert data["limit"] == limit


def test_equal_timestamps_still_page_without_overlap(client, alice, monkeypatch):
    # All posts share one date_posted; the id tie-breaker must keep pages disjoint.
    from datetime import UTC, datetime

    from fastapi_commercial_app.models import post_model

    fixed = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(post_model, "datetime", type("D", (), {"now": staticmethod(lambda tz=None: fixed)}))
    ids = create_posts(client, alice, 6)

    first = [p["id"] for p in get_page(client, skip=0, limit=3)["posts"]]
    second = [p["id"] for p in get_page(client, skip=3, limit=3)["posts"]]
    assert first + second == list(reversed(ids))


def test_deleted_posts_leave_the_count(client, alice):
    ids = create_posts(client, alice, 3)
    client.delete(f"/api/posts/{ids[0]}", headers=alice["headers"])

    data = get_page(client)
    assert data["total"] == 2
    assert ids[0] not in [p["id"] for p in data["posts"]]


@pytest.mark.parametrize(
    "params",
    [{"skip": -1}, {"limit": 0}, {"limit": 101}, {"limit": -5}, {"skip": "abc"}, {"limit": "ten"}],
)
def test_invalid_params_are_422(client, params):
    assert client.get("/api/posts", params=params).status_code == 422


def test_limit_100_is_allowed(client):
    assert client.get("/api/posts", params={"limit": 100}).status_code == 200


def test_listing_needs_no_auth(client, alice):
    create_posts(client, alice, 1)
    assert client.get("/api/posts").status_code == 200


# ------------------------------------------------------------- home page


def rendered_post_ids(html):
    # url_for renders absolute URLs (http://host/posts/1); match the title link of each article
    return [int(i) for i in re.findall(r'class="article-title" href="[^"]*/posts/(\d+)"', html)]


def test_home_renders_first_page_only(client, alice):
    ids = create_posts(client, alice, settings.posts_per_page + 5)

    html = client.get("/").text

    assert rendered_post_ids(html) == list(reversed(ids))[: settings.posts_per_page]
    assert 'id="loadMoreBtn"' in html
    assert f"const limit = {settings.posts_per_page};" in html
    assert f"let currentOffset = {settings.posts_per_page};" in html
    assert "let hasMore = true;" in html


def test_home_and_api_pages_line_up(client, alice):
    """Load More fetches skip=<rendered count>; it must continue right after the last rendered post."""
    ids = create_posts(client, alice, 25)
    expected = list(reversed(ids))

    rendered = rendered_post_ids(client.get("/").text)
    next_page = [p["id"] for p in get_page(client, skip=len(rendered), limit=settings.posts_per_page)["posts"]]

    assert rendered + next_page == expected[: len(rendered) + len(next_page)]


def test_home_without_more_posts_has_no_button(client, alice):
    create_posts(client, alice, 3)
    html = client.get("/").text

    assert len(rendered_post_ids(html)) == 3
    assert 'id="loadMoreBtn"' not in html
    assert "let hasMore = false;" in html
    assert "let currentOffset = 3;" in html


def test_home_when_empty(client):
    html = client.get("/").text
    assert "No posts yet." in html
    assert 'id="loadMoreBtn"' not in html


def test_posts_alias_route_is_paginated_too(client, alice):
    create_posts(client, alice, settings.posts_per_page + 1)
    assert len(rendered_post_ids(client.get("/posts").text)) == settings.posts_per_page


def test_home_escapes_post_content(client, alice):
    client.post(
        "/api/posts",
        json={"title": "<script>alert(1)</script>", "content": "x"},
        headers=alice["headers"],
    )
    html = client.get("/").text
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_utils_js_exports_helpers_used_by_home(client):
    js = client.get("/static/js/utils.js").text
    assert "export function escapeHtml" in js
    assert "export function formatDate" in js
    # quotes must be escaped: values are interpolated into quoted attributes
    assert "&quot;" in js and "&#39;" in js


# ------------------------------------------------------- user posts API


def get_user_page(client, user_id, **params):
    response = client.get(f"/api/users/{user_id}/posts", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_user_posts_only_returns_that_users_posts(client, alice, bob):
    alice_ids = create_posts(client, alice, 4)
    create_posts(client, bob, 3)

    data = get_user_page(client, alice["id"])

    assert [p["id"] for p in data["posts"]] == list(reversed(alice_ids))
    assert data["total"] == 4
    assert all(p["user_id"] == alice["id"] for p in data["posts"])


def test_user_posts_shape_and_default_limit(client, alice):
    create_posts(client, alice, 12)
    data = get_user_page(client, alice["id"])

    assert set(data) == {"posts", "total", "skip", "limit", "has_more"}
    assert len(data["posts"]) == 10
    assert data["limit"] == 10
    assert data["has_more"] is True


def test_user_posts_walk_all_pages(client, alice, bob):
    ids = []
    for _ in range(3):  # interleave authors so the filter matters
        ids += create_posts(client, alice, 3)
        create_posts(client, bob, 2)

    seen, skip = [], 0
    while True:
        data = get_user_page(client, alice["id"], skip=skip, limit=4)
        seen += [p["id"] for p in data["posts"]]
        skip += len(data["posts"])
        if not data["has_more"]:
            break

    assert seen == list(reversed(ids))


@pytest.mark.parametrize(
    "skip,limit,expected_count,expected_has_more",
    [(0, 3, 3, True), (3, 3, 2, False), (2, 3, 3, False), (5, 3, 0, False)],
)
def test_user_posts_skip_limit_and_has_more(client, alice, bob, skip, limit, expected_count, expected_has_more):
    create_posts(client, alice, 5)
    create_posts(client, bob, 10)  # must not count towards alice's total

    data = get_user_page(client, alice["id"], skip=skip, limit=limit)

    assert len(data["posts"]) == expected_count
    assert data["has_more"] is expected_has_more
    assert data["total"] == 5


def test_user_without_posts(client, alice, bob):
    create_posts(client, bob, 2)
    assert get_user_page(client, alice["id"]) == {"posts": [], "total": 0, "skip": 0, "limit": 10, "has_more": False}


def test_user_posts_unknown_user_is_404(client):
    response = client.get("/api/users/999/posts")
    assert response.status_code == 404
    assert response.json()["detail"] == "User not found"


@pytest.mark.parametrize("params", [{"skip": -1}, {"limit": 0}, {"limit": 101}])
def test_user_posts_invalid_params_are_422(client, alice, params):
    assert client.get(f"/api/users/{alice['id']}/posts", params=params).status_code == 422


# ------------------------------------------------------ user posts page


def test_user_page_renders_first_page_with_real_total(client, alice, bob):
    ids = create_posts(client, alice, settings.posts_per_page + 4)
    create_posts(client, bob, 3)

    html = client.get(f"/users/{alice['id']}/posts").text

    assert rendered_post_ids(html) == list(reversed(ids))[: settings.posts_per_page]
    assert f"Posts by alice ({settings.posts_per_page + 4})" in html
    assert 'id="loadMoreBtn"' in html
    assert f"const userId = {alice['id']};" in html
    assert f"let currentOffset = {settings.posts_per_page};" in html
    assert "let hasMore = true;" in html


def test_user_page_and_api_pages_line_up(client, alice, bob):
    ids = create_posts(client, alice, 23)
    create_posts(client, bob, 5)
    expected = list(reversed(ids))

    rendered = rendered_post_ids(client.get(f"/users/{alice['id']}/posts").text)
    next_page = [p["id"] for p in get_user_page(client, alice["id"], skip=len(rendered), limit=settings.posts_per_page)["posts"]]

    assert len(rendered) == settings.posts_per_page
    assert rendered + next_page == expected[: len(rendered) + len(next_page)]


def test_user_page_without_more_posts_has_no_button(client, alice):
    create_posts(client, alice, 2)
    html = client.get(f"/users/{alice['id']}/posts").text

    assert "Posts by alice (2)" in html
    assert 'id="loadMoreBtn"' not in html
    assert "let hasMore = false;" in html


def test_user_page_empty(client, alice):
    html = client.get(f"/users/{alice['id']}/posts").text
    assert "alice hasn&#39;t posted anything yet." in html or "alice hasn't posted anything yet." in html
    assert 'id="loadMoreBtn"' not in html


def test_user_page_unknown_user_is_404(client):
    assert client.get("/users/999/posts").status_code == 404
