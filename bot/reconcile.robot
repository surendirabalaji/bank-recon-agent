*** Settings ***
Documentation       Quarter-close bot: a port of tasks.robot from robocorp/example-quarter-close-challenge
...                 to our local mock site. For each company transaction it opens the bank account,
...                 searches the exact amount, and marks it Verified (exactly one hit) or Unverified.
...
...                 Needs the mock site running (python -m app.bank) and BANK_USER / BANK_PASSWORD in .env.
...                 Run:    robot --outputdir output bot/reconcile.robot
...                 Headed: HEADLESS=false robot --outputdir output bot/reconcile.robot

Library             Collections
Library             OperatingSystem
Library             Browser

Suite Setup         Load credentials from .env
Suite Teardown      Close Browser    ALL


*** Variables ***
${BASE_URL}         %{BASE_URL=http://127.0.0.1:5001}
${HEADLESS}         %{HEADLESS=true}
${FOUND_TEXT}       Showing 1 to 1 of 1 entries
${ACTIONS}          ${0}


*** Tasks ***
Complete the Quarter Close challenge
    ${start}=    Evaluate    time.time()    modules=time
    ${transaction_page}=    Open the transaction review website
    ${transactions}=    Get transactions
    Open the bank web application
    Log in to the bank web application
    ${matched_transactions}=    Match transactions    ${transactions}
    Switch Page    ${transaction_page}[page_id]
    Save transaction statuses    ${matched_transactions}
    Take a screenshot of the result
    Log the run summary    ${start}


*** Keywords ***
Load credentials from .env
    [Documentation]    Puts .env values into the environment. Only True/False is logged, never the values.
    Evaluate    dotenv.load_dotenv()    modules=dotenv
    ${ok}=    Evaluate    bool(os.environ.get("BANK_USER")) and bool(os.environ.get("BANK_PASSWORD"))
    ...    modules=os
    Should Be True    ${ok}    BANK_USER and BANK_PASSWORD must be set in .env

Count action
    [Documentation]    +1 for every click, type, read or select on the page.
    ${next}=    Evaluate    ${ACTIONS} + 1
    Set Suite Variable    ${ACTIONS}    ${next}

Open the transaction review website
    New Browser    chromium    headless=${HEADLESS}
    New Context
    ${transaction_page}=    New Page    ${BASE_URL}/review-transactions
    RETURN    ${transaction_page}

Open the bank web application
    Click    css=a.btn-peters
    Count action
    Switch Page    NEW

Log in to the bank web application
    Fill Secret    id=inputEmail    %BANK_USER
    Count action
    Fill Secret    id=inputPassword    %BANK_PASSWORD
    Count action
    Click    css=a >> text="Login"
    Count action

Get transactions
    ${transaction_elements}=    Get Elements    css=div[id^="transaction"]
    Count action
    ${transactions}=    Create List
    FOR    ${transaction_element}    IN    @{transaction_elements}
        ${id}=    Get Property    ${transaction_element}    id
        Count action
        ${account}=    Get Property    ${transaction_element} >> input[id^="PaymentAccount"]    value
        Count action
        ${amount}=    Get Property    ${transaction_element} >> input[id^="PaymentAmount"]    value
        Count action
        ${transaction}=    Create Dictionary    id=${id}    account=${account}    amount=${amount}
        Append To List    ${transactions}    ${transaction}
    END
    RETURN    ${transactions}

Match transactions
    [Arguments]    ${transactions}
    FOR    ${transaction}    IN    @{transactions}
        Open the account page    ${transaction}
        ${status}=    Search transaction and return status    ${transaction}
        Set To Dictionary    ${transaction}    status=${status}
        # One line per transaction for the live log on the demo home page (not a counted action).
        Log To Console    ${transaction}[id] ${transaction}[account] ${transaction}[amount] -> ${status}
    END
    RETURN    ${transactions}

Open the account page
    [Arguments]    ${transaction}
    Click    css=a >> text="${transaction}[account]"
    Count action

Search transaction and return status
    [Arguments]    ${transaction}
    Wait For Elements State    id=transactions
    Count action
    Type Text    css=.dataTable-search input.dataTable-input    ${transaction}[amount]
    Count action
    # Rule: Verified only if the count line reads exactly "Showing 1 to 1 of 1 entries".
    ${info}=    Get Text    css=.dataTable-info
    Count action
    ${status}=    Set Variable    Unverified
    IF    $info == $FOUND_TEXT
        ${status}=    Set Variable    Verified
    END
    RETURN    ${status}

Save transaction statuses
    [Arguments]    ${transactions}
    FOR    ${transaction}    IN    @{transactions}
        Select Options By
        ...    css=#${transaction}[id] select[id^="Status"]
        ...    value
        ...    ${transaction}[status]
        Count action
    END
    Click    id=submitbutton
    Count action

Take a screenshot of the result
    Wait For Elements State    css=#myModal .modal-content    visible
    Count action
    Take Screenshot    filename=${OUTPUT_DIR}/quarter_close_result    selector=css=#myModal .modal-content

Log the run summary
    [Arguments]    ${start}
    ${runtime}=    Evaluate    round(time.time() - ${start}, 2)    modules=time
    Log    Total actions: ${ACTIONS}, runtime: ${runtime} s    console=True
    ${metrics}=    Evaluate    json.dumps({"actions": ${ACTIONS}, "runtime_seconds": ${runtime}})    modules=json
    Create File    ${OUTPUT_DIR}/bot_metrics.json    ${metrics}
