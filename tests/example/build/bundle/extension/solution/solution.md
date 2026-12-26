The decision is what the model can do without. The **system message** holds its instructions, so losing it changes how the model behaves. The **newest messages** hold what the user is asking right now. That leaves the oldest messages to drop.

So the method sets the system message aside, pays for it first, and then collects messages from newest to oldest.

It stops at the first message that doesn't fit, even if an older, smaller one would. Skipping one would leave a gap: the model would read an answer without its question.

What this costs: everything that was dropped is forgotten completely. A summary of the dropped part would keep the essence, at the price of an extra model call.
