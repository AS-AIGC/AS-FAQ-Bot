# Contributing to AS-FAQ-Bot

Thank you for considering contributing to AS-FAQ-Bot! We welcome contributions from everyone. By participating in this project, you agree to abide by the [Code of Conduct](CODE_OF_CONDUCT.md).

## How Can You Contribute?

1. **Reporting Bugs**: If you find a bug, please report it by opening an issue.
2. **Suggesting Enhancements**: If you have an idea to improve the project, we would love to hear about it.
3. **Submitting Pull Requests**: If you have a code change, follow the steps below.

## Getting Started

### Step 1: Fork the Repository

1. Navigate to the [project repository](https://github.com/AS-AIGC/AS-FAQ-Bot).
2. Click on the "Fork" button at the top right of the page to create a copy of the repository under your GitHub account.

### Step 2: Clone Your Fork

Clone the forked repository to your local machine:

```bash
git clone https://github.com/<your-username>/AS-FAQ-Bot.git
cd AS-FAQ-Bot

```

### Step 3: Set Up the Upstream Remote

Configure a remote to sync changes with the original repository:

```bash
git remote add upstream https://github.com/AS-AIGC/AS-FAQ-Bot.git

```

### Step 4: Create a Branch

Create a new branch to work on your changes:

```bash
git checkout -b my-feature-branch

```

### Step 5: Install Dependencies

Ensure you have all necessary dependencies installed. Follow the instructions in the `README.md` of the sub-project you are changing.

### Step 6: Make Your Changes

Make your changes in the new branch you created. Ensure your code follows the style of the surrounding code and passes all tests. To run the back-end tests:

```bash
cd AS-FAQ-RAG
pip install -r requirements-dev.txt
pytest

```

### Step 7: Commit Your Changes

Commit your changes with a clear and descriptive commit message:

```bash
git add .
git commit -m "Add feature XYZ"

```

### Step 8: Push to Your Fork

Push your changes to your forked repository:

```bash
git push origin my-feature-branch

```

### Step 9: Open a Pull Request

1. Navigate to your forked repository on GitHub.
2. Click the "Compare & pull request" button.
3. Provide a detailed description of your changes and submit the pull request.

### Step 10: Respond to Feedback

Your pull request will be reviewed. Be prepared to make additional changes based on feedback. Once approved, your changes will be merged into the main branch.

## Additional Tips

- **Keep your fork up to date**: Regularly sync your fork with the upstream repository to stay updated with the latest changes.

```bash
git fetch upstream
git checkout main
git merge upstream/main

```

- **Write Tests**: Ensure that your changes are well-tested. If you're adding a new feature, include tests that cover the new functionality.
- **Follow the Coding Style**: Match the style and conventions of the surrounding code.

## Code of Conduct

Please read and follow our [Code of Conduct](CODE_OF_CONDUCT.md) to ensure a welcoming and inclusive community.

Thank you for contributing to AS-FAQ-Bot!
