from openai import OpenAI
import os
import sys
import argparse
from dotenv import load_dotenv

# Load environment variables if .env file exists
load_dotenv()

# Color setup for terminal output
_USE_COLOR = sys.stdout.isatty() and os.getenv("NO_COLOR") is None
_REASONING_COLOR = "\033[90m" if _USE_COLOR else ""
_RESET_COLOR = "\033[0m" if _USE_COLOR else ""

def main():
    # Set up argument parser
    parser = argparse.ArgumentParser(description="OpenAI API client for streaming responses")
    parser.add_argument("--prompt", "-p", type=str, help="The prompt to send to the model")
    parser.add_argument("--model", "-m", type=str, default="z-ai/glm-5.1", help="Model to use (default: z-ai/glm-5.1)")
    parser.add_argument("--temperature", "-t", type=float, default=1.0, help="Temperature setting (default: 1.0)")
    parser.add_argument("--top-p", type=float, default=1.0, help="Top-p sampling (default: 1.0)")
    parser.add_argument("--max-tokens", type=int, default=16384, help="Maximum tokens (default: 16384)")
    parser.add_argument("--api-key", type=str, help="NVIDIA API key (can also be set via NVIDIA_API_KEY env var)")
    parser.add_argument("--interactive", "-i", action="store_true", help="Run in interactive mode")

    args = parser.parse_args()

    # Get API key from arguments or environment
    api_key = args.api_key or os.getenv("NVIDIA_API_KEY")
    if not api_key:
        print("Error: API key not provided. Set it via --api-key argument or NVIDIA_API_KEY environment variable")
        sys.exit(1)

    # Initialize client
    client = OpenAI(
        base_url="https://integrate.api.nvidia.com/v1",
        api_key=api_key
    )

    if args.interactive:
        print("Interactive mode. Type 'exit' to quit.")
        while True:
            prompt = input("\033[92mYou: \033[0m")  # Green color for user input
            if prompt.lower() in ["exit", "quit"]:
                break

            print(f"{_REASONING_COLOR}Assistant: {_RESET_COLOR}", end="")

            try:
                completion = client.chat.completions.create(
                    model=args.model,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=args.temperature,
                    top_p=args.top_p,
                    max_tokens=args.max_tokens,
                    stream=True
                )

                for chunk in completion:
                    if not getattr(chunk, "choices", None):
                        continue
                    if len(chunk.choices) == 0 or getattr(chunk.choices[0], "delta", None) is None:
                        continue
                    delta = chunk.choices[0].delta
                    if getattr(delta, "content", None) is not None:
                        print(delta.content, end="")
                print()  # New line after response
            except Exception as e:
                print(f"\033[91mError: {str(e)}\033[0m")  # Red color for error
    else:
        # Use provided prompt or default
        prompt = args.prompt or "Hello, how are you?"

        print(f"{_REASONING_COLOR}Prompt: {_RESET_COLOR}{prompt}")
        print(f"{_REASONING_COLOR}Model: {_RESET_COLOR}{args.model}")
        print(f"{_REASONING_COLOR}Temperature: {_RESET_COLOR}{args.temperature}")
        print(f"{_REASONING_COLOR}Top-p: {_RESET_COLOR}{args.top_p}")
        print(f"{_REASONING_COLOR}Max tokens: {_RESET_COLOR}{args.max_tokens}")
        print(f"\033[92mAssistant: \033[0m", end="")  # Green color for assistant

        try:
            completion = client.chat.completions.create(
                model=args.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=args.temperature,
                top_p=args.top_p,
                max_tokens=args.max_tokens,
                stream=True
            )

            for chunk in completion:
                if not getattr(chunk, "choices", None):
                    continue
                if len(chunk.choices) == 0 or getattr(chunk.choices[0], "delta", None) is None:
                    continue
                delta = chunk.choices[0].delta
                if getattr(delta, "content", None) is not None:
                    print(delta.content, end="")
            print()  # New line after response
        except Exception as e:
            print(f"\033[91mError: {str(e)}\033[0m")  # Red color for error

if __name__ == "__main__":
    main()
