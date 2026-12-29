from scripts.check_action_pins import find_unpinned_actions


def test_full_commit_sha_is_accepted():
    workflow = (
        "      uses: actions/checkout@fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09 "
        "# v5"
    )

    assert find_unpinned_actions(workflow) == []


def test_mutable_tag_is_rejected():
    workflow = "      uses: actions/checkout@v5"

    assert find_unpinned_actions(workflow) == ["line 1: actions/checkout@v5"]


def test_local_action_is_allowed():
    workflow = "      uses: ./.github/actions/local-action"

    assert find_unpinned_actions(workflow) == []
