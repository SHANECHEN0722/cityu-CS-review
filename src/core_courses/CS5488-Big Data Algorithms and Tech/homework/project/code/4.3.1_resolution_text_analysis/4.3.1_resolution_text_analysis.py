
import argparse
import random
import re
from collections import Counter

import numpy as np
import pandas as pd
import pyarrow.dataset as ds
import matplotlib.pyplot as plt

from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer


# ============================================================
# 1. Configuration
# ============================================================

RANDOM_SEED = 42
BATCH_SIZE = 50000

# Maximum number of records sampled for TF-IDF
DEFAULT_TFIDF_SAMPLE = 50000

# Minimum document frequency for TF-IDF phrases
MIN_DF = 5
MAX_DF = 0.90

# Minimum frequency for N-grams
MIN_NGRAM_COUNT = 20

# Number of phrases saved
TOP_NGRAMS = 100
TOP_TFIDF_TERMS = 15

# Number of Complaint Types displayed in TF-IDF chart
TOP_COMPLAINT_TYPES = 8


# Generic words that do not describe government resolution actions.
CUSTOM_STOPWORDS = {
    # General administrative words
    "nyc",
    "city",
    "department",
    "agency",
    "office",
    "unit",
    "division",
    "bureau",

    # Generic complaint / service words
    "complaint",
    "complaints",
    "service",
    "services",
    "request",
    "requests",
    "customer",

    # Generic communication words
    "responded",
    "response",
    "received",
    "provided",
    "information",
    "contact",
    "called",
    "call",
    "email",
    "please",
    "regarding",
    "notified",
    "advised",
    "informed",
    "stated",
    "indicated",
    "requested",

    # Generic administrative expressions
    "record",
    "records",
    "number",
    "date",
    "time",
    "matter",
    "case",
    "issue",
    "following",
    "available",
    "additional",

    # Other generic words
    "would",
    "could",
    "should",
    "also",
    "however",
    "therefore",
    "within",
    "upon",
}

STOPWORDS = set(ENGLISH_STOP_WORDS).union(CUSTOM_STOPWORDS)


# Exact phrases that are repetitive or not useful
# for discovering government resolution patterns.
PHRASE_STOPWORDS = {
    "observed evidence",
    "responded observed evidence",
}


# ============================================================
# 2. Text processing
# ============================================================

TOKEN_PATTERN = re.compile(r"[a-z]{2,}")


def tokenize(text):
    """
    Convert text into lowercase alphabetic tokens.
    """
    if not isinstance(text, str):
        return []

    return TOKEN_PATTERN.findall(text.lower())


def normalize_phrase(tokens):
    return " ".join(tokens)


def build_category_stopwords(dataset):
    """
    Extract words from Complaint Type values.

    These words are excluded from text features so that
    TF-IDF focuses on resolution actions rather than
    complaint topics.
    """
    category_words = set()

    scanner = dataset.scanner(
        columns=["complaint_type"],
        batch_size=BATCH_SIZE
    )

    for batch in scanner.to_batches():
        values = batch.column(0).to_pylist()

        for value in values:
            if not value:
                continue

            words = tokenize(value)
            category_words.update(words)

    return category_words


def build_analyzer(stopwords):
    """
    Generate only original adjacent bigrams and trigrams.

    Important:
    We do NOT remove stopwords before generating n-grams.

    Every token in a phrase must be meaningful.
    Therefore, words separated by stopwords will never
    be artificially joined together.
    """

    def analyzer(text):
        tokens = tokenize(text)

        phrases = []

        for n in (2, 3):
            for i in range(len(tokens) - n + 1):

                window = tokens[i:i + n]

                # Reject phrases containing stopwords.
                if any(word in stopwords for word in window):
                    continue

                phrase = normalize_phrase(window)

                # Reject exact repetitive phrases.
                if phrase in PHRASE_STOPWORDS:
                    continue

                phrases.append(phrase)

        return phrases

    return analyzer


# ============================================================
# 3. Random reservoir sampling for TF-IDF
# ============================================================

class ReservoirSampler:

    def __init__(self, capacity, seed=42):
        self.capacity = capacity
        self.items = []
        self.seen = 0
        self.rng = random.Random(seed)

    def add(self, item):
        self.seen += 1

        if len(self.items) < self.capacity:
            self.items.append(item)
            return

        index = self.rng.randint(0, self.seen - 1)

        if index < self.capacity:
            self.items[index] = item


# ============================================================
# 4. Main data processing
# ============================================================

def process_data(input_path, output_dir, tfidf_sample_size):

    import os

    os.makedirs(output_dir, exist_ok=True)

    chart_dir = os.path.join(output_dir, "charts")
    os.makedirs(chart_dir, exist_ok=True)

    print("\n========== RESOLUTION TEXT ANALYSIS ==========")

    dataset = ds.dataset(input_path, format="parquet")

    available_columns = set(dataset.schema.names)

    required_columns = {
        "resolution_description",
        "complaint_type"
    }

    missing = required_columns - available_columns

    if missing:
        raise ValueError(
            f"Missing required columns: {missing}"
        )

    # --------------------------------------------------------
    # Step 1: Build stopwords
    # --------------------------------------------------------

    print("\n[1/4] Building stopwords...")

    category_stopwords = build_category_stopwords(dataset)

    final_stopwords = STOPWORDS.union(category_stopwords)

    print(f"English and custom stopwords: {len(STOPWORDS)}")
    print(f"Complaint Type words: {len(category_stopwords)}")
    print(f"Total stopwords: {len(final_stopwords)}")

    analyzer = build_analyzer(final_stopwords)

    # --------------------------------------------------------
    # Step 2: Scan data
    # --------------------------------------------------------

    print("\n[2/4] Processing resolution descriptions...")

    ngram_counter = Counter()

    sampler = ReservoirSampler(
        capacity=tfidf_sample_size,
        seed=RANDOM_SEED
    )

    total_records = 0
    valid_records = 0

    scanner = dataset.scanner(
        columns=[
            "resolution_description",
            "complaint_type"
        ],
        batch_size=BATCH_SIZE
    )

    for batch in scanner.to_batches():

        data = batch.to_pydict()

        descriptions = data["resolution_description"]
        complaint_types = data["complaint_type"]

        for description, complaint_type in zip(
            descriptions,
            complaint_types
        ):

            total_records += 1

            if not isinstance(description, str):
                continue

            description = description.strip()

            if not description:
                continue

            if not isinstance(complaint_type, str):
                continue

            complaint_type = complaint_type.strip()

            if not complaint_type:
                continue

            valid_records += 1

            # N-gram frequency
            phrases = analyzer(description)
            ngram_counter.update(phrases)

            # TF-IDF reservoir sample
            sampler.add({
                "complaint_type": complaint_type,
                "text": description
            })

        if total_records % 200000 == 0:
            print(
                f"Processed {total_records:,} records | "
                f"Valid {valid_records:,}"
            )

    print(f"\nTotal records: {total_records:,}")
    print(f"Valid records: {valid_records:,}")
    print(f"TF-IDF sample size: {len(sampler.items):,}")

    # --------------------------------------------------------
    # Step 3: N-gram Frequency
    # --------------------------------------------------------

    print("\n[3/4] Generating N-gram Frequency...")

    ngram_rows = [
        {
            "ngram": phrase,
            "frequency": count,
            "ngram_length": len(phrase.split())
        }
        for phrase, count in ngram_counter.most_common()
        if count >= MIN_NGRAM_COUNT
    ]

    ngram_df = pd.DataFrame(ngram_rows)

    if not ngram_df.empty:
        ngram_df = ngram_df.head(TOP_NGRAMS)

    ngram_path = os.path.join(
        output_dir,
        "ngram_frequency.csv"
    )

    ngram_df.to_csv(
        ngram_path,
        index=False,
        encoding="utf-8-sig"
    )

    print(f"Saved: {ngram_path}")

    # --------------------------------------------------------
    # Step 4: TF-IDF by Complaint Type
    # --------------------------------------------------------

    print("\n[4/4] Generating TF-IDF by Complaint Type...")

    if not sampler.items:
        raise ValueError("No valid records available for TF-IDF.")

    sample_df = pd.DataFrame(sampler.items)

    vectorizer = TfidfVectorizer(
        analyzer=analyzer,
        min_df=MIN_DF,
        max_df=MAX_DF,
        max_features=30000,
        sublinear_tf=True
    )

    try:
        tfidf_matrix = vectorizer.fit_transform(
            sample_df["text"].tolist()
        )
    except ValueError as exc:
        raise ValueError(
            "TF-IDF vocabulary is empty. "
            "Try lowering MIN_DF or reviewing stopwords."
        ) from exc

    feature_names = vectorizer.get_feature_names_out()

    tfidf_rows = []

    for complaint_type, indices in sample_df.groupby(
        "complaint_type"
    ).groups.items():

        indices = list(indices)

        group_matrix = tfidf_matrix[indices]

        mean_scores = np.asarray(
            group_matrix.mean(axis=0)
        ).ravel()

        top_indices = np.argsort(
            mean_scores
        )[::-1][:TOP_TFIDF_TERMS]

        for rank, idx in enumerate(top_indices, start=1):

            score = mean_scores[idx]

            if score <= 0:
                continue

            tfidf_rows.append({
                "complaint_type": complaint_type,
                "rank": rank,
                "phrase": feature_names[idx],
                "tfidf_score": float(score),
                "sample_count": len(indices)
            })

    tfidf_df = pd.DataFrame(tfidf_rows)

    if not tfidf_df.empty:
        tfidf_df = tfidf_df.sort_values(
            ["complaint_type", "rank"]
        )

    tfidf_path = os.path.join(
        output_dir,
        "tfidf_by_complaint_type.csv"
    )

    tfidf_df.to_csv(
        tfidf_path,
        index=False,
        encoding="utf-8-sig"
    )

    print(f"Saved: {tfidf_path}")

    # --------------------------------------------------------
    # Generate visualizations
    # --------------------------------------------------------

    print("\nGenerating charts...")

    plot_ngram_frequency(
        ngram_df,
        os.path.join(chart_dir, "01_ngram_frequency.png")
    )

    plot_tfidf(
        tfidf_df,
        os.path.join(chart_dir, "02_tfidf_by_complaint_type.png")
    )

    print("\n========== COMPLETED ==========")
    print(f"Output directory: {output_dir}")


# ============================================================
# 5. N-gram visualization
# ============================================================

def plot_ngram_frequency(df, output_path):

    if df.empty:
        print("No N-gram data to plot.")
        return

    plot_df = df.head(25).sort_values("frequency")

    plt.figure(figsize=(12, 9))

    plt.barh(
        plot_df["ngram"],
        plot_df["frequency"]
    )

    plt.xlabel("Frequency")
    plt.ylabel("N-gram")
    plt.title("Most Frequent Resolution Phrases")

    plt.tight_layout()
    plt.savefig(output_path, dpi=300)
    plt.close()

    print(f"Saved chart: {output_path}")


# ============================================================
# 6. TF-IDF visualization
# ============================================================

def plot_tfidf(df, output_path):

    if df.empty:
        print("No TF-IDF data to plot.")
        return

    complaint_counts = (
        df.groupby("complaint_type")["sample_count"]
        .first()
        .sort_values(ascending=False)
    )

    selected_types = complaint_counts.head(
        TOP_COMPLAINT_TYPES
    ).index.tolist()

    plot_df = df[
        df["complaint_type"].isin(selected_types)
    ].copy()

    if plot_df.empty:
        print("No TF-IDF data to plot.")
        return

    rows = int(np.ceil(len(selected_types) / 2))

    fig, axes = plt.subplots(
        rows,
        2,
        figsize=(16, rows * 5)
    )

    axes = np.array(axes).reshape(-1)

    for ax, complaint_type in zip(
        axes,
        selected_types
    ):

        group = plot_df[
            plot_df["complaint_type"] == complaint_type
        ].sort_values("tfidf_score")

        ax.barh(
            group["phrase"],
            group["tfidf_score"]
        )

        ax.set_title(complaint_type)
        ax.set_xlabel("Mean TF-IDF Score")
        ax.set_ylabel("Resolution Phrase")

    for ax in axes[len(selected_types):]:
        ax.axis("off")

    fig.suptitle(
        "Representative Resolution Phrases by Complaint Type",
        fontsize=15
    )

    plt.tight_layout()
    plt.savefig(output_path, dpi=300)
    plt.close()

    print(f"Saved chart: {output_path}")


# ============================================================
# 7. Command line
# ============================================================

def main():

    parser = argparse.ArgumentParser(
        description="NYC 311 Resolution Text Analysis"
    )

    parser.add_argument(
        "--input",
        required=True,
        help="Input Parquet file or directory"
    )

    parser.add_argument(
        "--output",
        default="./resolution_text_analysis",
        help="Output directory"
    )

    parser.add_argument(
        "--tfidf-sample",
        type=int,
        default=DEFAULT_TFIDF_SAMPLE,
        help="Maximum TF-IDF sample size"
    )

    args = parser.parse_args()

    process_data(
        input_path=args.input,
        output_dir=args.output,
        tfidf_sample_size=args.tfidf_sample
    )


if __name__ == "__main__":
    main()
