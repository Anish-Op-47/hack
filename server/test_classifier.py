import os
import pickle
import numpy as np

model_path = os.path.join(os.path.dirname(__file__), "models", "intent_classifier.pkl")
if os.path.exists(model_path):
    with open(model_path, "rb") as f:
        pipeline = pickle.load(f)
    
    test_queries = [
        "hello",
        "hi",
        "hey",
        "how are you",
        "tell me a joke",
        "who are you",
        "what is your name",
        "help",
        "open notepad",
        "search for running shoes",
        "write a python script"
    ]
    
    for q in test_queries:
        pred = pipeline.predict([q])[0]
        probs = pipeline.predict_proba([q])[0]
        confidence = np.max(probs)
        print(f"Query: \"{q}\" -> Predicted: {pred} (Confidence: {confidence:.2f})")
else:
    print("Model not found")
