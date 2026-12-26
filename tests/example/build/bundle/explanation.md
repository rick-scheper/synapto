# Keep a conversation in memory

## What we build

A language model remembers nothing between calls. Every time you ask it something, your program has to send the whole conversation again. In this lesson you write the part that holds that conversation: a **history**, a list of messages that knows how big it is.

At the end you can load a saved conversation from a file and see its size. Before this lesson you only had a single `Message`.

## Why size matters

A model reads text in **tokens**: pieces of a word, about four characters each in English. It can only take in a limited number of them at once, and that limit is called the **context window**. A history that doesn't know its own size will one day be too big to send.

```mermaid
flowchart LR
    file[transcript.txt] --> history[History]
    history -->|all messages| model[Language model]
    history -->|total tokens| you[You]
```

## How it fits together

`Message` holds one message and learns to estimate its own tokens. `History` holds the messages in order and adds those estimates up. A small script loads a transcript into a history and prints both.
