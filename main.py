"""
Python Practice Gallery

A casual collection of small Python exercises and mini-tools put together
while practicing the basics. Uses only the Python standard library.
"""

import random
import string


# --- 1. Basic Calculator ---

def calculate(a, b, op):
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if op == "/":
        if b == 0:
            raise ValueError("Cannot divide by zero")
        return a / b
    raise ValueError(f"Unknown operator: {op}")


# --- 2. Temperature Converter ---

def celsius_to_fahrenheit(c):
    return round((c * 9 / 5) + 32, 2)


def fahrenheit_to_celsius(f):
    return round((f - 32) * 5 / 9, 2)


# --- 3. String & Text Practice ---

def count_words(text):
    return len(text.split())


def count_vowels(text):
    vowels = "aeiou"
    return sum(1 for ch in text.lower() if ch in vowels)


def is_palindrome(text):
    cleaned = "".join(ch.lower() for ch in text if ch.isalnum())
    return bool(cleaned) and cleaned == cleaned[::-1]


def reverse_words(text):
    return " ".join(text.split()[::-1])


# --- 4. Number & Loop Exercises ---

def is_prime(n):
    if n < 2:
        return False
    for i in range(2, int(n ** 0.5) + 1):
        if n % i == 0:
            return False
    return True


def fibonacci(count):
    if count <= 0:
        return []
    seq = []
    a, b = 0, 1
    for _ in range(count):
        seq.append(a)
        a, b = b, a + b
    return seq


def fizzbuzz(limit):
    result = []
    for i in range(1, limit + 1):
        if i % 15 == 0:
            result.append("FizzBuzz")
        elif i % 3 == 0:
            result.append("Fizz")
        elif i % 5 == 0:
            result.append("Buzz")
        else:
            result.append(str(i))
    return result


def factorial(n):
    if n < 0:
        raise ValueError("Number must be non-negative")
    result = 1
    for i in range(2, n + 1):
        result *= i
    return result


# --- 5. Student Grade Helper ---

def grade_summary(scores):
    if not scores:
        raise ValueError("Scores list cannot be empty")
    avg = round(sum(scores) / len(scores), 2)
    if avg >= 90:
        letter = "A"
    elif avg >= 80:
        letter = "B"
    elif avg >= 70:
        letter = "C"
    elif avg >= 60:
        letter = "D"
    else:
        letter = "F"
    return {
        "average": avg,
        "highest": max(scores),
        "lowest": min(scores),
        "letter": letter,
    }


# --- 6. Random Password Generator ---

def generate_password(length=12, use_symbols=True):
    if length < 4:
        raise ValueError("Password length must be at least 4")
    chars = string.ascii_letters + string.digits
    if use_symbols:
        chars += "!@#$%^&*"
    return "".join(random.choice(chars) for _ in range(length))


# --- 7. Simple In-Memory To-Do List ---

def add_task(tasks, title):
    cleaned = title.strip()
    if not cleaned:
        raise ValueError("Task title cannot be empty")
    task = {"title": cleaned, "done": False}
    tasks.append(task)
    return task


def complete_task(tasks, index):
    if index < 0 or index >= len(tasks):
        raise IndexError("Invalid task number")
    tasks[index]["done"] = True
    return tasks[index]


def remove_task(tasks, index):
    if index < 0 or index >= len(tasks):
        raise IndexError("Invalid task number")
    return tasks.pop(index)


# --- Interactive Console Demos ---

def run_calculator():
    print("\n-- Calculator --")
    try:
        a = float(input("First number: "))
        op = input("Operator (+, -, *, /): ").strip()
        b = float(input("Second number: "))
        print("Result:", calculate(a, b, op))
    except ValueError as err:
        print("Error:", err)


def run_temperature_converter():
    print("\n-- Temperature Converter --")
    choice = input("Convert (1) C -> F or (2) F -> C: ").strip()
    try:
        value = float(input("Temperature: "))
        if choice == "1":
            print(f"{value} C = {celsius_to_fahrenheit(value)} F")
        elif choice == "2":
            print(f"{value} F = {fahrenheit_to_celsius(value)} C")
        else:
            print("Invalid option.")
    except ValueError:
        print("Please enter a valid number.")


def run_text_tools():
    print("\n-- Text Practice --")
    text = input("Enter a sentence: ")
    print("Word count:", count_words(text))
    print("Vowel count:", count_vowels(text))
    print("Palindrome?:", is_palindrome(text))
    print("Reversed words:", reverse_words(text))


def run_number_exercises():
    print("\n-- Number Exercises --")
    try:
        n = int(input("Enter a positive integer: "))
        print(f"Is {n} prime?:", is_prime(n))
        print(f"First {n} Fibonacci numbers:", fibonacci(n))
        print(f"FizzBuzz up to {n}:", ", ".join(fizzbuzz(n)))
        if n <= 20:
            print(f"{n}! =", factorial(n))
        else:
            print("Skipping factorial for numbers over 20.")
    except ValueError as err:
        print("Error:", err)


def run_grade_helper():
    print("\n-- Grade Summary --")
    raw = input("Enter scores separated by spaces (e.g. 85 90 78): ")
    try:
        scores = [float(x) for x in raw.split()]
        summary = grade_summary(scores)
        print(
            f"Average: {summary['average']} ({summary['letter']}) | "
            f"Highest: {summary['highest']} | Lowest: {summary['lowest']}"
        )
    except ValueError as err:
        print("Error:", err)


def run_password_generator():
    print("\n-- Password Generator --")
    try:
        length_text = input("Length (default 12): ").strip()
        length = int(length_text) if length_text else 12
        symbols = input("Include symbols? (y/n, default y): ").strip().lower() != "n"
        print("Generated password:", generate_password(length, symbols))
    except ValueError as err:
        print("Error:", err)


def run_todo_list(tasks):
    while True:
        print("\n-- Mini To-Do List --")
        if not tasks:
            print("(no tasks yet)")
        else:
            for idx, task in enumerate(tasks, start=1):
                mark = "x" if task["done"] else " "
                print(f"{idx}. [{mark}] {task['title']}")

        action = input("\n(a)dd, (d)one, (r)emove, (b)ack: ").strip().lower()
        if action == "b":
            break
        if action == "a":
            title = input("Task: ")
            try:
                add_task(tasks, title)
            except ValueError as err:
                print("Error:", err)
        elif action == "d":
            try:
                num = int(input("Task number to mark done: ")) - 1
                complete_task(tasks, num)
            except (ValueError, IndexError) as err:
                print("Error:", err)
        elif action == "r":
            try:
                num = int(input("Task number to remove: ")) - 1
                remove_task(tasks, num)
            except (ValueError, IndexError) as err:
                print("Error:", err)
        else:
            print("Unknown command.")


def run_guessing_game():
    print("\n-- Number Guessing Game --")
    secret = random.randint(1, 50)
    attempts = 0
    print("I picked a number between 1 and 50. Type 'q' to give up.")

    while True:
        guess_text = input("Your guess: ").strip().lower()
        if guess_text == "q":
            print(f"The number was {secret}.")
            break
        try:
            guess = int(guess_text)
        except ValueError:
            print("Enter a whole number.")
            continue

        attempts += 1
        if guess < secret:
            print("Too low!")
        elif guess > secret:
            print("Too high!")
        else:
            print(f"Correct! You got it in {attempts} tries.")
            break


def main():
    tasks = []
    menu = """
=== Python Practice Gallery ===
1. Basic Calculator
2. Temperature Converter
3. Text Tools (words, vowels, palindrome)
4. Number Exercises (prime, fibonacci, fizzbuzz, factorial)
5. Student Grade Summary
6. Random Password Generator
7. Mini To-Do List
8. Number Guessing Game
0. Exit
"""
    while True:
        print(menu)
        choice = input("Pick an example (0-8): ").strip()
        if choice == "0":
            print("Bye!")
            break
        if choice == "1":
            run_calculator()
        elif choice == "2":
            run_temperature_converter()
        elif choice == "3":
            run_text_tools()
        elif choice == "4":
            run_number_exercises()
        elif choice == "5":
            run_grade_helper()
        elif choice == "6":
            run_password_generator()
        elif choice == "7":
            run_todo_list(tasks)
        elif choice == "8":
            run_guessing_game()
        else:
            print("Please pick a number from 0 to 8.")


if __name__ == "__main__":
    main()
