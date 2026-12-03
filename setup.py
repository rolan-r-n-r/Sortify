from setuptools import setup

setup(
    name="Sortify",
    version="2026.2.22",
    description="AI-powered intelligent file organization system",
    author="Rolan Lobo",
    author_email="rolanlobo901@gmail.com",
    packages=['core', 'ui'],
    install_requires=[
        'PyQt6>=6.9.1',
        'apscheduler>=3.10.1',
        'numpy>=1.26.0,<3.0.0',
        'pillow>=11.1.0',
        'scikit-learn>=1.2.2',
        'spacy>=3.8.7',
        'tabulate>=0.9.0',
        'watchdog>=4.0.0',
        'sentence-transformers>=2.2.0',
        'pypdf>=4.0.0',
        'python-docx>=1.0.0',
    ],
    entry_points={
        'console_scripts': [
            'sortify=main:main',
        ],
    },
)
