class FixtureEmbedder:
    identity = "synthetic-fixture-v1"

    def embed_texts(self, texts):
        return [[1.0, 0.0] if "optical" in text.lower() else [0.0, 1.0] for text in texts]
