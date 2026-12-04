"""Seed the database with users (with profile pictures) and lots of posts.

Run from the repository root so it uses the same ./blog.db and .env as the app:

    uv run python scripts/populate_db.py            # 6 users, 150 posts
    uv run python scripts/populate_db.py --posts 500
    uv run python scripts/populate_db.py --reset    # wipe existing users/posts/pictures first

Every seeded user's password is "password123"; log in with e.g. corey@example.com.
"""

import argparse
import asyncio
import random
from datetime import UTC, datetime, timedelta
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import delete, func, select

from fastapi_commercial_app.database.connection_settings import AsyncSessionLocal, Base, engine
from fastapi_commercial_app.models import Post, User
from fastapi_commercial_app.auth import hash_password
from fastapi_commercial_app.image_utils import delete_profile_image, process_profile_image

PASSWORD = "password123"

# (username, avatar background); the last one keeps the default picture on purpose.
USERS = [
    ("corey", (52, 101, 164)),
    ("jane", (204, 85, 0)),
    ("sam", (46, 139, 87)),
    ("lena", (142, 68, 173)),
    ("omar", (192, 57, 43)),
    ("kim", None),
]

TOPICS = [
    "FastAPI", "SQLAlchemy", "async Python", "pagination", "JWT auth", "Pydantic",
    "file uploads", "testing with pytest", "Docker", "PostgreSQL", "caching", "background tasks",
]
TITLE_TEMPLATES = [
    "Getting started with {t}",
    "{t}: lessons learned",
    "Five mistakes I made with {t}",
    "Why I switched to {t}",
    "A practical guide to {t}",
    "{t} in production",
    "Debugging {t} the hard way",
    "Notes on {t}",
]
SENTENCES = [
    "I spent the weekend digging into {t} and wanted to write down what I found.",
    "The documentation for {t} is good, but a few details are easy to miss.",
    "My first attempt worked locally and fell over as soon as real traffic arrived.",
    "The fix turned out to be a one-line change once I understood the problem.",
    "If you are just starting out, keep the first version small and measurable.",
    "Benchmarks are only useful when they look like your real workload.",
    "Writing the tests first made the refactor much less scary.",
    "I would love to hear how other people approach {t}.",
    "Next time I will read the changelog before upgrading.",
    "There is still plenty to improve, but this is a solid starting point.",
]


def make_avatar(initial: str, color: tuple[int, int, int]) -> bytes:
    """A coloured square with the user's initial, built in memory."""
    img = Image.new("RGB", (512, 512), color)
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=300)
    draw.text((256, 256), initial.upper(), fill=(255, 255, 255), font=font, anchor="mm")
    buf = BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def make_post(rng: random.Random) -> tuple[str, str]:
    topic = rng.choice(TOPICS)
    title = rng.choice(TITLE_TEMPLATES).format(t=topic)[:100]
    paragraphs = [
        " ".join(s.format(t=topic) for s in rng.sample(SENTENCES, rng.randint(2, 4)))
        for _ in range(rng.randint(1, 3))
    ]
    return title, "\n\n".join(paragraphs)


async def reset(session) -> None:
    filenames = (await session.execute(select(User.image_file).where(User.image_file.is_not(None)))).scalars().all()
    await session.execute(delete(Post))
    await session.execute(delete(User))
    await session.commit()
    for filename in filenames:
        delete_profile_image(filename)
    print(f"Removed existing users, posts and {len(filenames)} profile picture(s).")


async def populate(post_count: int, do_reset: bool, seed: int) -> None:
    rng = random.Random(seed)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as session:
        if do_reset:
            await reset(session)

        emails = [f"{name}@example.com" for name, _ in USERS]
        existing = (await session.execute(select(func.count()).select_from(User).where(User.email.in_(emails)))).scalar_one()
        if existing:
            print("Seed users already exist. Run with --reset to recreate them.")
            return

        password_hash = hash_password(PASSWORD)  # one hash is enough for throwaway seed accounts
        users = []
        for name, color in USERS:
            image_file = process_profile_image(make_avatar(name[0], color)) if color else None
            users.append(User(username=name, email=f"{name}@example.com", password_hash=password_hash, image_file=image_file))
        session.add_all(users)
        await session.flush()

        # Spread posts over the last ~year, one every ~2.5 days, so ordering by date is meaningful.
        now = datetime.now(UTC)
        posts = []
        for i in range(post_count):
            title, content = make_post(rng)
            posted = now - timedelta(hours=i * 60 + rng.randint(0, 59), minutes=rng.randint(0, 59))
            posts.append(Post(title=title, content=content, user_id=rng.choice(users).id, date_posted=posted))
        session.add_all(posts)

        await session.commit()

    await engine.dispose()

    print(f"Created {len(USERS)} users ({sum(1 for _, c in USERS if c)} with profile pictures) and {post_count} posts.")
    print(f"Log in with any of {', '.join(emails)} / {PASSWORD}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--posts", type=int, default=150, help="number of posts to create (default: 150)")
    parser.add_argument("--reset", action="store_true", help="delete all users, posts and their pictures first")
    parser.add_argument("--seed", type=int, default=42, help="random seed for reproducible data")
    args = parser.parse_args()
    asyncio.run(populate(args.posts, args.reset, args.seed))


if __name__ == "__main__":
    main()
