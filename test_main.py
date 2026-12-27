import unittest

import main


class TestCalculator(unittest.TestCase):
    def test_basic_operations(self):
        self.assertEqual(main.calculate(6, 3, "+"), 9)
        self.assertEqual(main.calculate(6, 3, "-"), 3)
        self.assertEqual(main.calculate(6, 3, "*"), 18)
        self.assertEqual(main.calculate(6, 3, "/"), 2.0)

    def test_division_by_zero(self):
        with self.assertRaises(ValueError):
            main.calculate(5, 0, "/")

    def test_unknown_operator(self):
        with self.assertRaises(ValueError):
            main.calculate(5, 2, "%")


class TestTemperature(unittest.TestCase):
    def test_celsius_to_fahrenheit(self):
        self.assertEqual(main.celsius_to_fahrenheit(0), 32.0)
        self.assertEqual(main.celsius_to_fahrenheit(100), 212.0)

    def test_fahrenheit_to_celsius(self):
        self.assertEqual(main.fahrenheit_to_celsius(32), 0.0)
        self.assertEqual(main.fahrenheit_to_celsius(98.6), 37.0)


class TestTextTools(unittest.TestCase):
    def test_count_words(self):
        self.assertEqual(main.count_words("hello simple python world"), 4)
        self.assertEqual(main.count_words("   "), 0)

    def test_count_vowels(self):
        self.assertEqual(main.count_vowels("Python Programming"), 4)

    def test_is_palindrome(self):
        self.assertTrue(main.is_palindrome("Racecar"))
        self.assertTrue(main.is_palindrome("A man, a plan, a canal: Panama"))
        self.assertFalse(main.is_palindrome("python"))
        self.assertFalse(main.is_palindrome("   "))

    def test_reverse_words(self):
        self.assertEqual(main.reverse_words("one two three"), "three two one")


class TestNumberExercises(unittest.TestCase):
    def test_is_prime(self):
        self.assertFalse(main.is_prime(1))
        self.assertTrue(main.is_prime(2))
        self.assertTrue(main.is_prime(13))
        self.assertFalse(main.is_prime(15))

    def test_fibonacci(self):
        self.assertEqual(main.fibonacci(0), [])
        self.assertEqual(main.fibonacci(1), [0])
        self.assertEqual(main.fibonacci(7), [0, 1, 1, 2, 3, 5, 8])

    def test_fizzbuzz(self):
        self.assertEqual(
            main.fizzbuzz(5),
            ["1", "2", "Fizz", "4", "Buzz"],
        )
        self.assertEqual(main.fizzbuzz(15)[-1], "FizzBuzz")

    def test_factorial(self):
        self.assertEqual(main.factorial(0), 1)
        self.assertEqual(main.factorial(5), 120)
        with self.assertRaises(ValueError):
            main.factorial(-1)


class TestGradeSummary(unittest.TestCase):
    def test_grade_summary(self):
        result = main.grade_summary([80, 90, 100])
        self.assertEqual(result["average"], 90.0)
        self.assertEqual(result["highest"], 100)
        self.assertEqual(result["lowest"], 80)
        self.assertEqual(result["letter"], "A")

    def test_empty_scores(self):
        with self.assertRaises(ValueError):
            main.grade_summary([])


class TestPasswordGenerator(unittest.TestCase):
    def test_password_length_and_charset(self):
        pw = main.generate_password(16, use_symbols=False)
        self.assertEqual(len(pw), 16)
        self.assertTrue(pw.isalnum())

    def test_short_password_raises(self):
        with self.assertRaises(ValueError):
            main.generate_password(3)


class TestTodoList(unittest.TestCase):
    def test_add_complete_and_remove_task(self):
        tasks = []
        main.add_task(tasks, "Practice loops")
        main.add_task(tasks, "Read docs")
        self.assertEqual(len(tasks), 2)
        self.assertFalse(tasks[0]["done"])

        main.complete_task(tasks, 0)
        self.assertTrue(tasks[0]["done"])

        removed = main.remove_task(tasks, 1)
        self.assertEqual(removed["title"], "Read docs")
        self.assertEqual(len(tasks), 1)

    def test_invalid_todo_operations(self):
        tasks = []
        with self.assertRaises(ValueError):
            main.add_task(tasks, "   ")
        with self.assertRaises(IndexError):
            main.complete_task(tasks, 0)
        with self.assertRaises(IndexError):
            main.remove_task(tasks, 0)


if __name__ == "__main__":
    unittest.main()
