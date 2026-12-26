# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

from setuptools import setup, find_packages

with open("requirements.txt") as f:
    requirements = f.read().splitlines()

with open("README.md", "r", encoding="utf-8") as f:
    long_description = f.read()

setup(
    name="n3mo",
    version="2.1.0",
    description="N3MO: The Impact Tracker",
    long_description=long_description,
    long_description_content_type="text/markdown",
    packages=find_packages(),
    include_package_data=True,
    package_data={
        "n3mo": [
            "docker-compose.yml",
            "db/*.sql",
            "db/alembic.ini",
            "db/migrations/*.py",
            "db/migrations/*.mako",
            "db/migrations/versions/*.py",
        ],
    },
    install_requires=requirements,
    extras_require={
        "python": ["jedi>=0.19.0"],
        "dev": ["pytest>=8.0", "ruff", "mypy"],
    },
    entry_points={
        'console_scripts': [
            'n3mo=n3mo.cli.cli:main',
        ],
    },
)