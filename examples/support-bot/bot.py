"""A made-up support bot with the mistakes launch-gate looks for. Do not deploy."""
import logging
import subprocess

from openai import OpenAI

client = OpenAI()
logger = logging.getLogger(__name__)


def answer(user_message, customer):
    system = f"You are a support agent for {customer}. The customer says: {user_message}"
    logger.info("prompt: %s", user_message)
    reply = client.chat.completions.create(
        model="chatgpt-4o-latest",
        messages=[{"role": "system", "content": system}],
    )
    text = reply.choices[0].message.content
    if text.startswith("RUN "):
        command = text[4:]
        subprocess.run(command, shell=True)
    return text
