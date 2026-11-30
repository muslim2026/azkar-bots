# azkar-bots

Telegram azkar bot scripts, one commit per version, oldest to newest:

1. azkar_bot.py (first version)
2. azkar_bot1.py
3. azkar_bot2.py (the live one)
4. update package: azkar_daily_content.json, azkar_bot3.py
5. azkar_bot4.py (Previous/Next buttons on morning and evening adhkar, same message edited in place) and the updated azkar_daily_content.json (21 morning, 19 evening; Ikhlas, Falaq and Nas are separate title items with "3 times")

The token is read from the BOT_TOKEN environment variable. No secrets in the repo.
The daily content stays inactive until "approved" in azkar_daily_content.json is set to true by the owner.
