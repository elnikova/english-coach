"""Show the models your key can use. Run it with: python models.py"""

from dotenv import load_dotenv

load_dotenv()

from coach.llm import LlmError, best_model, list_models, model_name, provider  # noqa: E402

if __name__ == "__main__":
    print(f"Provider: {provider()}   Current model: {model_name()}\n")
    try:
        names = list_models()
    except LlmError as error:
        print(f"Error: {error}")
    else:
        if not names:
            print("The model list is available for Gemini only.")
        best = best_model(names)
        for name in names:
            print("  ", name, "  ← recommended" if name == best else "")
        if best:
            print(f"\nPut this in your .env file:  COACH_MODEL={best}")
