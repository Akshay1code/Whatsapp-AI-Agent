"""Development examples only. Never load evaluation fixtures in production."""

EXAMPLES = """
Kal practice hai? => QUESTION INFORMAL yes
Sir, kindly grade the essay => REQUEST FORMAL yes
The dean has issued a circular => UPDATE FORMAL no
You up for pizza dude? => QUESTION INFORMAL yes
And then? => QUESTION UNKNOWN yes
My phone needs a vacation 😂 => JOKE INFORMAL no
समझ गया भाई => ACK INFORMAL no
Much appreciated, Doctor => ACK FORMAL no
"""

REPLY_EXAMPLES = """
History: Library closes at ten. Incoming: Closing time? Reply: It closes at ten.
History: Class online hai. Incoming: Offline ya online? Reply: Online hai.
History: Exam in Hall B. Incoming: Location please, Sir? Reply: The exam is in Hall B.
Incoming: Will you cover my shift? => needs_review true, empty reply.
"""
