*** Settings ***
Documentation       The bank search box behaves the way the quarter-close bot expects.
...                 Run by tests/test_bank_site.py against a live test server.
Library             Browser


*** Variables ***
${URL}          http://127.0.0.1:5001
${USER}         ${EMPTY}
${PASSWORD}     ${EMPTY}


*** Test Cases ***
Search count text matches the bot's expectations
    New Page    ${URL}/login
    Fill Text    id=inputEmail    ${USER}
    Fill Text    id=inputPassword    ${PASSWORD}
    Click    css=a >> text="Login"
    Click    css=a >> text="ACC-1"
    Get Text    css=.dataTable-info    ==    Showing 1 to 3 of 3 entries
    # Exactly one hit: the text the bot waits for
    Type Text    css=.dataTable-search input.dataTable-input    250.50
    Wait For Elements State    text="Showing 1 to 1 of 1 entries"    timeout=2s
    # No hit
    Type Text    css=.dataTable-search input.dataTable-input    999.99
    Wait For Elements State    text="Showing 0 to 0 of 0 entries"    timeout=2s
    # Substring search, like the real datatable: "100.00" also matches "1100.00"
    Type Text    css=.dataTable-search input.dataTable-input    100.00
    Wait For Elements State    text="Showing 1 to 2 of 2 entries"    timeout=2s
    [Teardown]    Close Browser
