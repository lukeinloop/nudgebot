# NudgeBot
**NudgeBot** is a Discord bot designed to help students stay organized and keep track of their coursework. The bot connects a class Discord server with Canvas to provide students with assignment information, reminders, and other useful course updates directly through Discord.

The goal of the bot is to make it easier for students to manage assignments and communicate with classmates without constantly switching between Discord and Canvas. 

> **!!WARNING!!** Academic Proof of Concept
>
> NudgeBot is a semester long class project and proof of concept. It is not intended for production use and **should not** be used with real or sensitive Canvas credentials.
>
> The current implementation **does not securely store Canvas API keys**. The bot is only run when needed for development and demonstrations.
>
> These limitations are intentional for the scope of the current project. A production implementation would require more work around credential security, authentication, database management, and other security concerns.

## Project Status

NudgeBot is currently an **academic proof of concept** under active development as part of OU's Software Engineering course.

This project is currently focused on implementing and demonstrating core Discord and Canvas integration. Features and implementation details may change throughout the semester as development continues.

NudgeBot is **not currently intended for production use** and should not be used with real or sensitive Canvas or Discord credentials.

## Features 

### Currently Implemented
 * Discord slash commands
 * Canvas account linking
 * Canvas API integration
 * Retrieval of Canvas courses
 * SQLite database for user and Canvas info
 * Assignment due date reminders
 * Submission status
 * Canvas announcements to DM
 * Discord Poll to Canvas Grade
 * Settings customization
 * and more!

## Installation
### For Users
The current version of NudgeBot is a proof of concept project and is not intended for use by the general public.  
  
A public bot invite link will not be provided while the project is in its current proof of concept state.

### For Developers
#### Requirements
- Python 3.13 or newer
- A Discord application and bot
- A Discord development server
- A Canvas account with permissions to generate API keys
- Git

#### Installing Dependencies 
Clone the repository and install the required Python libraries: 
```
pip install -r requirements.txt
```
The project currently uses the following libraries:
- aiosqlite
- discord.py
- httpx
- python-dotenv
- cryptography
- canvasapi

#### Environment Variables
Create a copy of the `.env-example` file and rename it to `.env`. 
  
The `.env-example` file is the template for the environment variables required to run the bot. Do not commit your `.env` file as it contains sensitive credentials.

The .env file should contain the configuration required to run the bot:  
```
TOKEN=discord_bot_token  
GUILD_ID=discord_server_id  
DB_PATH=path_to_sqlite_database.db/.sqlite
KEY_PATH=path_to_encryption_key_file_.key
CANVAS_URL=url_to_insitution_canvas_page (e.g., https://canvas.ou.edu)  
```
Copy the token from the Discord Developer Portal > Applications > NudgeBot > Bot and paste it in for the `TOKEN` environment variable.

Do not commit .env or any other file containing sensitive credentials to the repository.

#### Running the Bot
Once the dependencies and environment variables have been configured run:    
```
python main.py
```   
The application will initialize the database before starting the bot.

## Usage
NudgeBot currently supports the following slash commands.
  
### `/help`

- Lists all available commands in alphabetical order, with admin-only tools marked accordingly.
  
- Does not require a linked Canvas account.

### `/link`  
  
- Begins the Canvas account linking process.

- The bot sends instructions to the user through a direct message on Discord. The user can then provide their Canvas API token through the DM.

**WARNING:** Canvas API tokens are **not** currently stored securely. Do **not** use a sensitive Canvas account with this proof of concept implementation. 
  
### `/courses`  
  
- Retrieves the active courses associated with the linked Canvas account.  
  
- The bot displays the course names along with the course ID in an ephemeral message, which means the message is only visible to the user who invoked the command. 

### `/assignments`

- Retrieves upcoming assignments from the user's linked Canvas account.

- Users can specify the number of days ahead to view assignments, with the default set to 7 days.

- Users can also filter assignments by a specific course using the optional course parameter.

- The bot displays the assignment name, course, due date, time remaining, and a link to the assignment on Canvas.

- The assignments are organized by their due dates, with the earliest deadlines shown first. Results are displayed in an ephemeral message, meaning only the user who invoked the command can see them.

### `/reminders`

- Turns assignment reminders on or off and sets when they are sent. When reminders are on, NudgeBot DMs the user before each assignment, quiz, or graded discussion is due.

- Options:
  - `enabled`: `True` to turn reminders on, `False` to turn them off
  - `lead_times` *(optional)*: how long before the due date to remind, written as a number and a unit (`m` minutes, `h` hours, `d` days, `w` weeks), separated by commas or spaces, e.g. `1d, 2h`. Up to 5 lead times, each between 5 minutes and 2 weeks. Defaults to `1d, 1h` the first time. Turning reminders off keeps the saved lead times.

- A background loop checks Canvas every 5 minutes (set `NOTIFY_INTERVAL_MINUTES` in `.env` to change this). Each reminder is a DM with the assignment name, course, due date in the user's own time zone, and a link to Canvas, for example:
  ```
  ⏰ Reminder: Homework 5 is due in 2 hours
  Course: CS 3203
  Due: Friday, December 11, 2026 11:59 PM
  ```

- How reminders are chosen:
  - Each reminder is sent once. If several lead times pass at once (for example right after reminders are turned on), the user gets one DM, not several.
  - Work that is already submitted, checked off in the Canvas planner, past due, or in a muted course is skipped.
  - If a due date changes, the user is reminded again for the new date.
  - If the user's DMs are closed, nothing is marked as sent, so the reminder is retried on the next check.

- Related commands:
  - `/announcement_dms enabled:` DMs the user new Canvas announcements from their courses, starting from when it is turned on.
  - `/notification_settings`: shows the user's reminder settings, lead times, and muted courses.
  - `/mute_course course:` / `/unmute_course course:` stops or restarts reminders and announcement DMs for one course. Muted courses still appear in `/assignments`.
  - `/test_notification`: sends a test DM to check that NudgeBot can reach the user.

- All replies are ephemeral. Reminders are DMs, so users need **Direct Messages** turned on in the server's Privacy Settings.

- Settings are stored in the `NotificationSetting` table, and sent reminders in `SentNotification`. Sent records are deleted after 30 days.

- Security (mapped to our M9-S3 CWE activity):
  - **CWE-306 (missing authentication for critical function):** `/link` saves whatever is DMed to the bot, so before `/reminders`, `/announcement_dms`, `/mute_course`, or `/unmute_course` turn anything on or change settings, `authenticate_canvas_user()` asks Canvas (`/users/self`) whether the saved token is valid. Unlinked users and rejected tokens are refused with instructions to `/link` again. Turning reminders off is always allowed, since Discord already verifies who ran the command. If Canvas starts rejecting a token while reminders are running, that user's notifications are paused and they get one DM explaining how to relink, so the bot stops reusing a bad token.

### `/poll` *(teachers and TAs)*

- Starts a timed participation poll in the current channel. Students press the **Participate** button, and when the poll closes everyone who participated and has run `/link` gets the poll's points posted to a Canvas assignment.

- Options:
  - `question`: the question to ask (up to 300 characters)
  - `minutes`: how long the poll stays open (1-120)
  - `points`: points each participant gets (0.1-1000)
  - `course_id`: the Canvas course ID (the number in the course's Canvas URL)
  - `assignment_id`: the Canvas assignment ID (the number in the assignment's Canvas URL)

- When the poll closes, the bot posts a summary saying how many participants got points, who wasn't linked to Canvas, and who Canvas returned an error for. People are listed without being pinged.

- If anyone missed their points, the summary has a **Retry** button. After Canvas comes back up, the teacher relinks an expired token, or students run `/link`, the person who started the poll can press Retry to post the missing points. Only the poll creator can use it, and it works for 60 minutes after the poll closes.

- A participant's existing grade on the assignment gets **replaced**, so use a separate assignment for each poll (e.g. "Participation - Nov 3").

- Security (mapped to our M9-S3 CWE activity):
  - **CWE-306 / CWE-862 (missing authentication / authorization):** `/poll` only works in servers and is hidden from members without **Manage Server** by default. Server admins can change who sees it under Server Settings > Integrations > NudgeBot. Before the poll is posted, Canvas is asked whether the person running it can edit grades in that course, so students are refused before any poll appears. Only the poll creator can press Retry.
  - **CWE-639 (authorization bypass through user-controlled key):** each participant is matched to Canvas with their own linked token, so nobody can collect points for someone else.
  - **CWE-20 (improper input validation):** course and assignment IDs must be numbers, so they can't change which Canvas API endpoint gets called. The question, minutes and points all have limits.
  - **CWE-200 (exposure of sensitive information):** Canvas tokens are never printed or sent to Discord, error output only shows the error type, and the poll question and summary can't ping `@everyone` or roles.
  - `CANVAS_URL` must be `https://`, and every Canvas request has a 10 second timeout.
  - Running polls are kept in memory. If the bot restarts while a poll is open, that poll is lost and no points are posted.
  - Each person can have up to 3 polls running at once.


### `/performance` *(server admins)*

- Shows a report for NudgeBot, detailing: uptime, latency, error count, whether email alerts are on, and the five most recent log entries.

- Users may optionally elect to send a test_alert to ensure email alerts are working properly.

- When a command crashes, the error is logged and emailed to the address in `ALERT_EMAIL`.
  
### `/priority_list`
  
- Retrieves upcoming assignments from the user's linked Canvas account and ranks them based on assignment importance and deadline urgency.

- Users can specify the number of days ahead to view assignments, with the default set to 7 days and a maximum of 60 days.

- Users can also filter assignments by a specific course using the optional course parameter.

- Each assignment receives a priority score out of 100, calculated using a weighted combination of assignment point value and deadline urgency. 

- Higher-value assignments receive greater priority, while assignments with closer deadlines are considered more urgent.

- The bot displays the assignment name, course, point value, priority score, due date, and a link to the assignment on Canvas when available.

- Assignments are organized from highest to lowest priority, with earlier deadlines used to break ties between assignments with equal priority scores.

### `/setup_announcements`
 - Configures Canvas Announcements to be sent from a particular course in a particular channel  
  **NOTE**: must be a professor to configure this

 - The bot will continually poll Canvas for new Announcements, and send them as they come. No more getting an email notification that class is cancelled 15 minutes after you've already been sitting there!

### `/remove_announcements`
 - Stops Canvas Announcements from being sent in the given Discord channel.

## Development
NudgeBot is collaboratively developed as part of a semester long university course. 
  
All branches should correspond to a sprint backlog item.

## Developer Setup and Unit Testing

1. **Clone the NudgeBot repository and navigate to the project directory:**

   ```bash
   git clone https://github.com/lukeinloop/nudgebot.git
   cd nudgebot
   ```

2. **Install dependencies**

   Make sure Python is installed. Create and activate a virtual environment.

   **Windows:**

   ```bash
   py -3 -m venv venv
   venv\Scripts\activate
   ```

   > **PowerShell users:** if `venv\Scripts\activate` fails with "running scripts is disabled on this system", run the command below, then run `venv\Scripts\activate` again. It only applies to the current PowerShell window.
   >
   > ```bash
   > Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
   > ```


   **macOS/Linux:**

   ```bash
   python3.14 -m venv venv || python3.13 -m venv venv
   source venv/bin/activate
   ```

   Install the required dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. **Run Unit Tests**

   NudgeBot uses Python's unittest framework to test bot functionality. Unit tests use mocked Discord interactions and Canvas API responses, so a running Discord bot or real Canvas credentials are not required for the assignments tests.

   To run the assignment unit tests, execute the following command from the project's root directory:

   ```bash
   python -m unittest discover -s test -p "TEST_FILE_NAME_HERE" -v
   ```

   To run all unit tests in the test directory:

   ```bash
   python -m unittest discover -s test -p "*_test.py" -v
   ```

   A successful test run will display `OK` in the terminal.

### Feature Branches
For new features, create a new feature branch using:  
`feat/<feature-name-or-backlog-ID>`

For example:  
`feat/assignment_reminders`    
`feat/courses`

### Bug Fixes
Bugs should receive their own branch using:  
`bug/<bug-name-or-backlog-ID>`

For example:  
`bug/discord_token_storage`  
`bug/assignment_reminder_delay`

### Pull Requests
Once a feature or bug fix is complete:
1. Push the branch to the repository 
2. Open a pull request targeting main
3. Ensure the changes are formatted and tested
4. Wait and see if unit tests pass
5. Request a code review
6. Merge the pull request once the review process has been completed

### Code Formatting 
This project uses the [Black Python formatter](https://pypi.org/project/black/).
  
Before submitting a pull request, format the project with:  
  
`black .`

Contributions should be formatted with Black before being merged into the main branch.

## Security
NudgeBot is currently not suitable for handling real user credentials or sensitive information. 
  
Known limitations include:  
- While Canvas API tokens are encrypted before stored, they are passed in plaintext to the application (Discord is unencrypted) and the key file is stored locally and unprotected.
- Application has not undergone a formal security audit
- The current database deployment is meant for development rather than production deployment
  
These limitations are part of the current proof of concept implementation.  
  
A production implementation would require at least:
- A more secure credential management strategy
- Appropriate authentication
- Persistent and properly secured database infrastructure
- Backups
- Migrations
- Access controls
- Monitoring 
- Security testing

## Authors and acknowledgment
Originally written for the CS-3203 Software Engineering class at the University of Oklahoma in Fall 2026.

Group K: Luke Sewell, Janes Le, Daniel Brown, Jordan DeJarnett, Will Craddock, Thaufinn Altaf.

## License
Copyright 2026. All rights reserved. Luke Sewell, Janes Le, Daniel Brown, Jordan DeJarnett, Will Craddock, Thaufinn Altaf.

This repository is publicly available for course related review and collaboration. No open source license is currently granted.

Unless a license is added to this repository, the source code should not be assumed to be available for reuse, modification, or redistribution.  
  
If the project team and course instructor decide to release the project under an open source license later on, the appropriate license will be added here.
