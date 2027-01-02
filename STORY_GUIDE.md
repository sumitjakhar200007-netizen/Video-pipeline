# Make a true-story video from your phone

You need: Chrome on the phone, signed in to github.com as the owner of this repository. No paid service.

## 1. Get a script from a free chat

Open a free chat that can search the web (Claude, ChatGPT or Gemini). Copy this whole box (button at its top right), write your
story in the first line, and send it.

```text
STORY: (write it here: who or what, where, which year)

Write the narration of a YouTube video about this true story for my channel AI.recapclips. Search the web first and open at least 6 pages with details. Use only facts that are on pages you opened. If the story is not well documented, tell me so and suggest a better one.

HOW IT MUST SOUND
- Simple English, present tense, like a thriller. Most sentences have 4 to 12 words. One thought per sentence.
- 1,300 to 1,600 words of narration in total. Count them.
- It starts with two hook lines, together under 25 words: the first shows the impossible thing, the second turns it around. No greeting. Never talk about "this video".
- Then 5 to 7 chapters: the most dramatic moment first, then how it began, then forward in time to the end, then what really happened and what is exaggerated, then one or two similar true cases, then how the people lived on. The last lines answer the question of the hook and ask the viewer one question with "Tell me in the comments."
- Hold back the important thing, then say it in one very short DARK line. About one line in five is DARK.
- Say every fact only once. No invented names, thoughts, words or details. Quotation marks only for real quotes from a source. Say "about" when sources differ.

PICTURES
- 60 to 66 pictures. Each is one sentence of 20 to 40 words for an image AI that does not know the story: who (age, clothes, hair), doing what, where, camera angle, light, and how many people there are. Repeat age, clothes and hair every time a person comes back, also when only a part of the body is seen or the person is far away. Never write only "a person" or "a body".
- Real people are never recognisable: show them from behind, far away, or with the face hidden. No names, no text, no blood.

FORMAT: use exactly these labels in capitals, each followed by a colon. No other headings and no comments.
TITLE: under 90 characters, says plainly what happens, ends with | True Story
TITLE 2: another way to say it
THUMBNAIL: one sentence for the image AI: one person in close-up in the right half with a strong emotion, at the most impossible moment, bright light on the person, the left half dark and nearly empty. The face is invented; if the real person is still alive, the face is turned away or covered
THUMBNAIL WORDS: 2 to 4 very short words, best with a number of years, that make people ask a question and do not repeat the title, in two rows like this: FROZEN | 40 YEARS
STYLE: place, decade, season of the pictures in a few words
PICTURE: ...
SAY: first hook line
PICTURE: ...
DARK: second hook line
CHAPTER: name of the chapter in 2 to 5 words
PICTURE: ...
SAY: 1 to 4 short sentences
SCREEN: a number or 1 to 3 words shown big with the next line (only about 10 times)
SAY: ...
(and so on to the end)
DESCRIPTION: 3 sentences for YouTube
TAGS: 15 search words with commas
SOURCES: the full links of the pages you opened

If it does not fit in one answer, stop after a SAY line and go on in the next answer when I write "go on".
```

Copy the answer. If it came in two parts, copy them one by one.

## 2. Start the video

1. Open the repository on github.com, tap **Actions**, then **Make true story**, then **Run workflow**.
2. Paste the script in the first box (second part in the second box). Leave the rest empty. Tap the green **Run workflow**.
3. Wait one to two hours. You can close the page. The free pictures are enough for **one** video a day.
   Start the next video at least 24 hours after the last one drew its pictures, otherwise it stops as NOT FINISHED.

Only a topic instead of a script also works (third box), but the free AI behind it writes weaker scripts, and many are rejected.

## 3. Get the files

Open the run. Its page says **READY**, **NO VIDEO** or **NOT FINISHED**.

- **READY**: on the repository's main page tap **Releases**, then your video. Tap the `.mp4` to download it, then
  `thumbnail-1.jpg` or `thumbnail-2.jpg` (the same without words is there too), `UPLOAD-DETAILS.txt` and `TAGS.txt`. Watch the whole video before you upload it. The page is private while it is a draft, so
  never tap "Publish release".
- **NO VIDEO**: copy the message into the chat that wrote the script. It answers with a corrected script. Go to step 2.
- **NOT FINISHED**: the free pictures of the day were used up. 24 hours after your last video was drawn, press Run workflow with only the
  video's number in the "Go on with" box.

## 4. Change wrong pictures

Every picture was looked at by an AI, but it misses some. Open `all-pictures.jpg`: each picture has a number, and red numbers are the ones the
AI did not like. Press Run workflow with the video's number, and in the last box the wrong pictures, for example:

    5, 12: an empty country road at night, one parked red car, seen from behind, 30

A description after the colon is optional. The same page then gets the new video. Two more things work in that box:

    thumbnail: an old woman with white hair, wide open eyes, in close-up on the right, dark hospital behind her
    words: FROZEN | 40 YEARS

Separate several wishes with a semicolon (;).

## What the robot checks

- Length, hook, repeats, filler, very long sentences: the script is refused.
- Numbers, years, names and quotes must be on the source pages it opens by itself. A free AI then compares every line with those
  pages. One wrong fact, or more than two lines without proof: the script is refused.
- If you opened the sources yourself and the robot is wrong, switch on "I checked the facts myself".
- It cannot judge whether a story is interesting. That is your part.
