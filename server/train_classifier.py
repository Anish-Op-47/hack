import os
import pickle
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

# ── Training Data ──
DATA = [
    # Commerce
    ("buy headphones on amazon", "commerce"),
    ("purchase a macbook pro", "commerce"),
    ("add wireless earbuds to cart", "commerce"),
    ("checkout my shopping cart", "commerce"),
    ("find cheap running shoes", "commerce"),
    ("compare prices for iphone 15", "commerce"),
    ("how much does boiron arsenicum cost", "commerce"),
    # Coding
    ("explain how a binary search tree works", "coding"),
    ("debug this syntax error on line 12", "coding"),
    ("write a python function to merge lists", "coding"),
    ("why am i getting an unexpected eof error", "coding"),
    ("help me build a binary search algorithm", "coding"),
    ("explain the react useeffect hook", "coding"),
    ("suggest a fix for this typescript compilation issue", "coding"),
    # Desktop
    ("open visual studio code", "desktop"),
    ("switch to terminal window", "desktop"),
    ("open spotify and play focus music", "desktop"),
    ("click on finder in the dock", "desktop"),
    ("open terminal", "desktop"),
    ("minimize the browser window", "desktop"),
    ("open safari and navigate to github", "desktop"),
    # Documentation
    ("open notes app and write down the list", "documentation"),
    ("make a note of this recipe", "documentation"),
    ("save this quote to my notes", "documentation"),
    ("create a note named coding ideas", "documentation"),
    ("document this summary in notes", "documentation"),
    ("take a note of what alex said", "documentation"),
    # General
    ("summarize the main content of this article", "general"),
    ("navigate to wikipedia dot org", "general"),
    ("what is the weather like in san francisco", "general"),
    ("read the first paragraph on the page", "general"),
    ("find restaurants near stanford university", "general"),
    ("describe the layout of this web page", "general"),
    ("hello", "general"),
    ("hi", "general"),
    ("hey", "general"),
    ("how are you", "general"),
    ("who are you", "general"),
    ("what is your name", "general"),
    ("tell me a joke", "general"),
    ("what can you do", "general"),
    ("help me", "general"),
    ("good morning", "general"),
    ("good afternoon", "general"),
    # Medical
    ("I am not feeling well", "medical"),
    ("I have a headache what medicine should I take", "medical"),
    ("find cold medicine", "medical"),
    ("is pseudoephedrine safe with Lisinopril", "medical"),
    ("is this drug safe for me", "medical"),
    ("check drug safety and interactions", "medical"),
    ("search CVS for medicine for cough", "medical"),
    ("I have a fever and sore throat", "medical"),
    ("what is the dosage for metformin", "medical"),
    ("is it safe to take advil with high blood pressure", "medical"),
]

def train_model():
    print("[Trainer] Starting classifier model training...")
    texts, labels = zip(*DATA)
    
    # Create an NLP pipeline: TF-IDF vectorizer + Logistic Regression classifier
    pipeline = Pipeline([
        ('tfidf', TfidfVectorizer(ngram_range=(1, 2), lowercase=True)),
        ('clf', LogisticRegression(C=10.0, max_iter=200))
    ])
    
    # Train the pipeline
    pipeline.fit(texts, labels)
    
    # Save the model
    os.makedirs("models", exist_ok=True)
    model_path = os.path.join("models", "intent_classifier.pkl")
    with open(model_path, "wb") as f:
        pickle.dump(pipeline, f)
        
    print(f"[Trainer] Model successfully trained and saved to {model_path}")
    
    # Quick self-test
    test_queries = [
        "order some medicine on amazon",
        "why did my test run fail",
        "open the vs code editor",
        "write a note about the meeting",
        "read the news summary"
    ]
    
    print("\n[Trainer] Running validation tests:")
    for q in test_queries:
        pred = pipeline.predict([q])[0]
        probs = pipeline.predict_proba([q])[0]
        confidence = np.max(probs)
        print(f"  Query: \"{q}\" -> Predicted: {pred} (Confidence: {confidence:.2f})")

if __name__ == "__main__":
    train_model()
